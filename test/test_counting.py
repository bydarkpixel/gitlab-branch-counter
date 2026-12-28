from support import REAL_GIT, CounterTestCase


class CountingTest(CounterTestCase):
    def test_the_first_number_is_one_and_the_next_is_two(self):
        self.assertEqual(self.number(), 1)
        self.assertEqual(self.number(), 2)
        self.assertEqual(self.commit_count(), 2)

    def test_start_is_used_only_for_a_branch_without_a_counter(self):
        self.assertEqual(self.number(BRANCH_COUNTER_START=250), 250)
        self.assertEqual(self.number(BRANCH_COUNTER_START=900), 251)
        self.assertEqual(self.number('develop', BRANCH_COUNTER_START=0), 0)
        self.assertEqual(self.number('develop'), 1)

    def test_a_retried_pipeline_gets_the_same_number_without_a_new_commit(self):
        self.assertEqual(self.number(pipeline=11), 1)
        self.assertEqual(self.number(pipeline=12), 2)
        self.assertEqual(self.number(pipeline=11), 1)
        self.assertEqual(self.number(pipeline=1), 3)
        self.assertEqual(self.commit_count(), 3)

    def test_it_remembers_the_last_thousand_pipelines(self):
        self.number()
        name = self.file_of('main')
        history = ''.join('pipeline %d %d\n' % (number, number) for number in range(2000, 1000, -1))
        self.commit_files('build-counters', {name: 'branch main\nlast 2000\n' + history})

        self.assertEqual(self.number(pipeline=5000), 2001)
        lines = self.git('cat-file', 'blob', 'build-counters:' + name).splitlines()
        self.assertEqual(len([line for line in lines if line.startswith('pipeline ')]), 1000)
        self.assertIn('pipeline 5000 2001', lines)
        self.assertNotIn('pipeline 1001 1001', lines)
        self.assertEqual(self.number(pipeline=1002), 1002)

    def test_each_branch_counts_alone(self):
        self.assertEqual(self.number('main'), 1)
        self.assertEqual(self.number('main'), 2)
        self.assertEqual(self.number('release/1.4'), 1)
        self.assertEqual(self.number('main'), 3)

    def test_it_touches_only_the_counter_branch(self):
        self.commit_files('main', {'app.txt': 'code'})
        before = self.git('rev-parse', 'main')

        self.number()

        self.assertEqual(self.git('rev-parse', 'main'), before)
        self.assertEqual(sorted(self.branches()), ['build-counters', 'main'])
        files = self.git('ls-tree', '-r', '--name-only', 'build-counters').split()
        self.assertEqual(files, ['.branch-counter', self.file_of('main')])

    def test_the_name_of_the_counter_branch_and_of_the_variable_can_change(self):
        result = self.run_counter(BRANCH_COUNTER_BRANCH='ci/numbers', BRANCH_COUNTER_VARIABLE='APP_BUILD')

        self.assertEqual(result.report, 'APP_BUILD=1\n')
        self.assertEqual(self.branches(), ['ci/numbers'])

    def test_it_refuses_a_branch_that_it_did_not_make(self):
        self.commit_files('main', {'app.txt': 'code'})
        before = self.git('rev-parse', 'main')

        result = self.run_counter('develop', BRANCH_COUNTER_BRANCH='main')

        self.assertNotEqual(result.code, 0)
        self.assertIn('was not made by branch-counter', result.output)
        self.assertIsNone(result.report)
        self.assertEqual(self.git('rev-parse', 'main'), before)

    def test_a_counter_can_be_set_by_hand_even_with_windows_line_ends(self):
        self.number()
        name = self.file_of('main')
        self.commit_files('build-counters', {name: 'branch main\r\nlast 500'})

        self.assertEqual(self.number(), 501)

    def test_a_broken_counter_file_fails_the_job_and_is_not_reset(self):
        self.number()
        name = self.file_of('main')

        for content in ['', 'last twelve\n', 'last 012\n', 'last -1\n', 'last 1\nlast 2\n', '<<<<<<<\n']:
            with self.subTest(content=content):
                self.commit_files('build-counters', {name: content + '# edited\n'})
                commits = self.commit_count()

                result = self.run_counter()

                self.assertNotEqual(result.code, 0, result.output)
                self.assertIsNone(result.report)
                self.assertEqual(self.commit_count(), commits)


class ParallelTest(CounterTestCase):
    def test_twenty_pipelines_at_once_get_twenty_numbers_without_gaps(self):
        started = [self.start() for _ in range(20)]
        results = [self.finish(job) for job in started]

        self.assertEqual([result.code for result in results], [0] * 20, '\n'.join(r.output for r in results))
        self.assertEqual(sorted(result.number for result in results), list(range(1, 21)))
        self.assertEqual(self.commit_count(), 20)
        self.assertEqual(self.git('rev-list', '--merges', 'build-counters'), '')

    def test_parallel_branches_share_the_counter_branch_safely(self):
        branches = ['a', 'b', 'c'] * 5
        started = [self.start(branch) for branch in branches]
        results = [self.finish(job) for job in started]

        for branch in 'abc':
            numbers = [result.number for name, result in zip(branches, results) if name == branch]
            self.assertEqual(sorted(numbers), [1, 2, 3, 4, 5])

    def test_the_same_pipeline_twice_at_once_gets_one_number(self):
        started = [self.start(pipeline=42) for _ in range(4)]

        self.assertEqual([self.finish(job).number for job in started], [1, 1, 1, 1])
        self.assertEqual(self.commit_count(), 1)


class RejectedPushTest(CounterTestCase):
    def test_when_another_pipeline_is_faster_it_takes_the_following_number(self):
        flag = self.directory / 'raced'
        # Just before the first push, a whole second job runs and pushes.
        self.shim(
            'git',
            'case " $* " in *" push "*)\n'
            '  if [ ! -e "{flag}" ]; then\n'
            '    : > "{flag}"\n'
            '    CI_PIPELINE_ID=2 CI_PROJECT_DIR="{directory}" sh "{script}" > "{directory}/other.log" 2>&1\n'
            '  fi ;;\n'
            'esac\n'
            'exec "{git}" "$@"\n'.format(flag=flag, directory=self.directory, script=self.script, git=REAL_GIT),
        )

        self.assertEqual(self.number(pipeline=1), 2)
        self.assertEqual((self.directory / 'branch-counter.env').read_text(), 'BUILD_NUMBER=1\n')
        self.assertEqual(self.commit_count(), 2)

    def test_a_push_that_fails_a_few_times_is_repeated(self):
        count = self.directory / 'rejections'
        self.server_hook('echo x >> "%s"\n[ "$(wc -l < "%s")" -gt 2 ]\n' % (count, count))

        self.assertEqual(self.number(), 1)

    def test_a_protected_counter_branch_fails_the_job_and_shows_the_reason(self):
        self.number()
        count = self.directory / 'rejections'
        self.server_hook('echo x >> "%s"\necho "You are not allowed to push to this branch" >&2\nexit 1\n' % count)

        result = self.run_counter()

        self.assertNotEqual(result.code, 0)
        self.assertIsNone(result.report)
        self.assertIn('You are not allowed to push to this branch', result.output)
        self.assertIn('no number was reserved after 5 attempts', result.output)
        self.assertIn('Allow Git push requests to the repository', result.output)
        self.assertEqual(len(count.read_text().split()), 5)
        self.assertEqual(self.commit_count(), 1)

    def test_attempts_limit_the_tries(self):
        self.server_hook('exit 1\n')

        result = self.run_counter(BRANCH_COUNTER_ATTEMPTS=2)

        self.assertNotEqual(result.code, 0)
        self.assertIn('after 2 attempts', result.output)
        self.assertIsNone(result.report)

    def test_an_unreachable_repository_is_an_error_and_not_a_new_counter(self):
        result = self.run_counter(CI_PROJECT_PATH='group/missing', BRANCH_COUNTER_ATTEMPTS=2)

        self.assertNotEqual(result.code, 0)
        self.assertIsNone(result.report)

    def test_it_asks_gitlab_not_to_start_a_pipeline_and_never_forces(self):
        options = self.directory / 'options'
        arguments = self.directory / 'arguments'
        self.server_hook('echo "$GIT_PUSH_OPTION_0" >> "%s"\n' % options)
        self.shim('git', 'printf "%%s\\n" "$*" >> "%s"\nexec "%s" "$@"\n' % (arguments, REAL_GIT))

        self.number()

        self.assertEqual(options.read_text(), 'ci.skip\n')
        # Git waits without end for a server that does not answer.
        for line in arguments.read_text().splitlines():
            if str(self.directory / 'group') in line or 'file://' in line:
                self.assertIn('http.lowSpeedTime=30', line)
        self.assertIn('[skip ci]', self.git('log', '-1', '--format=%s', 'build-counters'))
        pushes = [line for line in arguments.read_text().splitlines() if ' push ' in line]
        self.assertEqual(len(pushes), 1)
        self.assertNotIn('--force', pushes[0])
        self.assertNotIn(' -f ', pushes[0])
        self.assertNotIn(' +', pushes[0])


if __name__ == '__main__':
    import unittest

    unittest.main()
