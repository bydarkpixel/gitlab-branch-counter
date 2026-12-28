import subprocess
import tempfile
import unittest
from pathlib import Path

from support import ROOT, TEMPLATE, script_from_template


class TemplateTest(unittest.TestCase):
    def test_the_template_is_built_from_the_current_source(self):
        with tempfile.TemporaryDirectory() as directory:
            built = Path(directory) / 'branch-counter.yml'
            subprocess.run(['sh', str(ROOT / 'scripts' / 'build.sh'), str(built)], check=True)

            self.assertEqual(
                built.read_text(encoding='utf-8'),
                TEMPLATE.read_text(encoding='utf-8'),
                'run scripts/build.sh and commit the result',
            )

    def test_the_script_in_the_template_is_the_source_file(self):
        source = (ROOT / 'src' / 'branch-counter.sh').read_text(encoding='utf-8')

        self.assertEqual(script_from_template(), source)

    def test_the_image_in_ci_is_the_default_image_of_the_template(self):
        workflow = (ROOT / '.github' / 'workflows' / 'test.yml').read_text(encoding='utf-8')
        image = TEMPLATE.read_text(encoding='utf-8').split('    image:\n      default: ')[1].split('\n')[0]

        self.assertIn('container: ' + image + '\n', workflow)

    def test_gitlab_will_not_replace_text_inside_the_script(self):
        # "$[[ ... ]]" is filled in by GitLab before the shell sees it: an input there could become code.
        self.assertNotIn('$[[', script_from_template())


if __name__ == '__main__':
    unittest.main()
