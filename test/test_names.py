from support import CounterTestCase, gitlab_slug

NAMES = [
    'main',
    'Main',
    'MAIN',
    'feature/login',
    'feature-login',
    'feature_login',
    'Feature/Login',
    '-leading-dash',
    '--upload-pack=touch${IFS}pwned',
    '$(touch${IFS}pwned)',
    '`touch${IFS}pwned`',
    'x;touch${IFS}pwned',
    'a&&touch${IFS}pwned|cat',
    'quote\'s"and"more',
    '%s%n',
    '{braces}!#@,=+',
    'no\u00a0break\u2003space',
    'ветка/задача',
    'ветка/задачa',
    '功能/登录',
    '\U0001f680',
    'long/' + 'x' * 230 + '/1',
    'long/' + 'x' * 230 + '/2',
]


class BranchNameTest(CounterTestCase):
    def test_every_name_has_its_own_safe_file(self):
        for branch in NAMES:
            with self.subTest(branch=branch):
                self.assertEqual(self.number(branch), 1)

        for branch in NAMES:
            with self.subTest(branch=branch):
                self.assertEqual(self.number(branch), 2)

        files = self.counter_files()
        self.assertEqual(len(files), len(NAMES))
        self.assertEqual(len({name.lower() for name in files}), len(NAMES))

        for name in files:
            self.assertRegex(name, r'\Acounters/[a-z0-9][a-z0-9-]{0,50}-[0-9a-f]{40}\Z')

        for branch in NAMES:
            self.file_of(branch)

        self.assertEqual(list(self.directory.rglob('pwned')), [])
        self.assertNotIn('@', self.git('log', '--format=%s', 'build-counters'))


class ReplacedNameTest(CounterTestCase):
    def test_a_name_that_the_runner_filled_with_a_secret_is_not_saved_or_shown(self):
        cases = [
            ('fix-$DEPLOY_KEY', 'fix-hunter2'),
            ('fix-$EMPTY', 'fix-'),
            ('$DEPLOY_KEY', 'hunter2'),
            ('ветка-$DEPLOY_KEY', 'ветка-hunter2'),
            ('fix-$DEPLOY_KEY', 'fix-' + 'hunter2' * 20),
        ]

        for real, replaced in cases:
            for variables in ({}, {'CI_MERGE_REQUEST_SOURCE_BRANCH_NAME': replaced, 'CI_MERGE_REQUEST_SOURCE_PROJECT_ID': 7}):
                with self.subTest(real=real, merge_request=bool(variables)):
                    result = self.run_counter(
                        None if variables else replaced, CI_COMMIT_REF_SLUG=gitlab_slug(real), **variables
                    )

                    self.assertNotEqual(result.code, 0)
                    self.assertIn('Rename the branch', result.output)
                    self.assertNotIn('hunter2', result.output)
                    self.assertIsNone(result.report)
                    self.assertEqual(self.branches(), [])


class Sha256Test(CounterTestCase):
    object_format = 'sha256'

    def test_a_repository_with_sha256_counts_too(self):
        self.assertEqual([self.number(), self.number(), self.number('other')], [1, 2, 1])


class PipelineKindTest(CounterTestCase):
    def test_a_tag_pipeline_has_no_counter(self):
        result = self.run_counter(None, CI_COMMIT_TAG='v1.0.0', CI_COMMIT_REF_NAME='v1.0.0')

        self.assertNotEqual(result.code, 0)
        self.assertIn('no branch', result.output)
        self.assertIsNone(result.report)
        self.assertEqual(self.branches(), [])

    def test_a_merge_request_counts_for_its_source_branch(self):
        self.assertEqual(self.number('feature'), 1)

        number = self.number(None, CI_MERGE_REQUEST_SOURCE_BRANCH_NAME='feature', CI_MERGE_REQUEST_SOURCE_PROJECT_ID=7)

        self.assertEqual(number, 2)

    def test_a_merge_request_from_a_fork_cannot_move_a_counter(self):
        self.number('main')

        result = self.run_counter(
            None, CI_MERGE_REQUEST_SOURCE_BRANCH_NAME='main', CI_MERGE_REQUEST_SOURCE_PROJECT_ID=8
        )

        self.assertNotEqual(result.code, 0)
        self.assertIn('fork', result.output)
        self.assertIsNone(result.report)
        self.assertEqual(self.commit_count(), 1)

    def test_the_counter_branch_has_no_counter(self):
        result = self.run_counter('build-counters')

        self.assertNotEqual(result.code, 0)
        self.assertEqual(self.branches(), [])

    def test_wrong_settings_fail_before_anything_is_written(self):
        wrong = [
            {'BRANCH_COUNTER_START': '-1'},
            {'BRANCH_COUNTER_START': '1.5'},
            {'BRANCH_COUNTER_START': '010'},
            {'BRANCH_COUNTER_ATTEMPTS': '0'},
            {'BRANCH_COUNTER_VARIABLE': 'A=B'},
            {'BRANCH_COUNTER_VARIABLE': '1ST'},
            {'BRANCH_COUNTER_BRANCH': 'two words'},
            {'CI_PIPELINE_ID': '1/e'},
        ]

        for variables in wrong:
            with self.subTest(variables=variables):
                process, job, _ = self.start(**variables)
                process.communicate(timeout=60)

                self.assertNotEqual(process.returncode, 0)
                self.assertFalse((job / 'branch-counter.env').exists())
                self.assertEqual(self.branches(), [])
