"""Runs the script exactly as GitLab gets it, against bare repositories on this computer."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / 'templates' / 'branch-counter.yml'
SHELL = os.environ.get('TEST_SHELL', 'sh').split()
REAL_GIT = shutil.which('git')


def script_from_template():
    lines = TEMPLATE.read_text(encoding='utf-8').split('\n')
    start = lines.index('    - |') + 1
    end = lines.index('  artifacts:')

    return '\n'.join(line[6:] for line in lines[start:end]) + '\n'


def gitlab_slug(name):
    """The same steps as Gitlab::Utils.slugify."""
    return re.sub(r'[^a-z0-9]', '-', name.lower())[:63].strip('-')


class Result:
    def __init__(self, process, directory, variable):
        self.code = process.returncode
        self.output = process.stdout.decode('utf-8', 'replace')
        report = directory / 'branch-counter.env'
        self.report = report.read_text() if report.exists() else None
        self.number = None

        if self.report is not None:
            name, value = self.report.strip().split('=')
            assert name == variable and value.isdigit(), self.report
            self.number = int(value)


class CounterTestCase(unittest.TestCase):
    object_format = 'sha1'

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.server = self.directory / 'group' / 'project.git'
        self.script = self.directory / 'script.sh'
        self.script.write_text('set -e\n' + script_from_template(), encoding='utf-8')
        self.pipeline = 1000
        self.environment = {
            'PATH': os.environ['PATH'],
            'HOME': str(self.directory),
            'TMPDIR': str(self.directory),
            'GIT_CONFIG_NOSYSTEM': '1',
        }

        self.git(
            'init', '-q', '--bare', '--object-format=' + self.object_format, str(self.server), repository=None
        )
        self.git('config', 'receive.advertisePushOptions', 'true')

    def git(self, *arguments, repository='server', input=None):
        command = [REAL_GIT]

        if repository == 'server':
            command += ['--git-dir', str(self.server)]

        environment = dict(
            self.environment,
            GIT_AUTHOR_NAME='Test',
            GIT_AUTHOR_EMAIL='test@example.com',
            GIT_COMMITTER_NAME='Test',
            GIT_COMMITTER_EMAIL='test@example.com',
        )
        process = subprocess.run(
            command + list(arguments), input=input, env=environment, stdout=subprocess.PIPE, check=True
        )

        return process.stdout.decode('utf-8')

    def start(self, branch='main', pipeline=None, **variables):
        if pipeline is None:
            self.pipeline += 1
            pipeline = self.pipeline

        job = Path(tempfile.mkdtemp(dir=self.directory, prefix='job-'))
        environment = dict(
            self.environment,
            CI_SERVER_URL='file://' + str(self.directory),
            CI_SERVER_HOST='gitlab.example.com',
            CI_PROJECT_PATH='group/project',
            CI_PROJECT_ID='7',
            CI_PROJECT_DIR=str(job),
            CI_PIPELINE_ID=str(pipeline),
            CI_COMMIT_SHA='a' * (64 if self.object_format == 'sha256' else 40),
        )

        if branch is not None:
            environment['CI_COMMIT_BRANCH'] = branch

        source = variables.get('CI_MERGE_REQUEST_SOURCE_BRANCH_NAME', branch)

        if source is not None:
            environment['CI_COMMIT_REF_SLUG'] = gitlab_slug(source)

        environment.update({name: str(value) for name, value in variables.items()})
        process = subprocess.Popen(
            SHELL + [str(self.script)], cwd=job, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )

        return process, job, environment.get('BRANCH_COUNTER_VARIABLE', 'BUILD_NUMBER')

    def finish(self, started):
        process, job, variable = started
        process.stdout = process.communicate(timeout=120)[0]

        return Result(process, job, variable)

    def run_counter(self, branch='main', pipeline=None, **variables):
        return self.finish(self.start(branch, pipeline, **variables))

    def number(self, branch='main', pipeline=None, **variables):
        result = self.run_counter(branch, pipeline, **variables)
        self.assertEqual(result.code, 0, result.output)

        return result.number

    def counter_files(self, store='build-counters'):
        names = self.git('ls-tree', '-r', '-z', '--name-only', store).split('\0')

        return [name for name in names if name.startswith('counters/')]

    def file_of(self, branch, store='build-counters'):
        for name in self.counter_files(store):
            if '\nbranch ' + branch + '\n' in self.git('cat-file', 'blob', store + ':' + name):
                return name

        self.fail('no counter file for ' + branch)

    def commit_count(self, store='build-counters'):
        return int(self.git('rev-list', '--count', store))

    def branches(self):
        return self.git('for-each-ref', '--format=%(refname:short)', 'refs/heads').split()

    def commit_files(self, branch, files):
        """Commits to a branch of the server the way a person would, on top of what is there."""
        clone = Path(tempfile.mkdtemp(dir=self.directory, prefix='clone-'))
        self.git('init', '-q', str(clone), repository=None)

        def work(*arguments):
            return self.git('-C', str(clone), *arguments, repository=None)

        if branch in self.branches():
            work('fetch', '-q', str(self.server), branch)
            work('checkout', '-q', 'FETCH_HEAD')

        for name, content in files.items():
            path = clone / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode('utf-8'))

        work('add', '-A')
        work('commit', '-q', '-m', 'by hand')
        work('push', '-q', str(self.server), 'HEAD:refs/heads/' + branch)

    def server_hook(self, body):
        hook = self.server / 'hooks' / 'pre-receive'
        hook.write_text('#!/bin/sh\n' + body)
        hook.chmod(0o755)

    def shim(self, name, body):
        """Puts a program in front of the real one, to watch or to interrupt the script."""
        directory = self.directory / 'shims'
        directory.mkdir(exist_ok=True)
        path = directory / name
        path.write_text('#!/bin/sh\n' + body)
        path.chmod(0o755)
        self.environment['PATH'] = str(directory) + os.pathsep + os.environ['PATH']
