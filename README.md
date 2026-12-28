# GitLab branch counter

A build number for every branch of your GitLab project, starting where you want, like `BUILD_NUMBER` in Jenkins.

```
main          1, 2, 3, 4
release/1.4   1, 2
```

GitLab's `CI_PIPELINE_IID` is one counter for the whole project, so pipelines of other branches leave gaps in your versions ([gitlab#23844](https://gitlab.com/gitlab-org/gitlab/-/issues/23844)). This template adds one small job that takes the next number of the current branch and gives it to the later jobs.

- pipelines that run at the same time never get the same number
- a retried job gets the number its pipeline already has
- no server and no API: the counters are files in a branch of your own repository

## Install

Add to `.gitlab-ci.yml`:

```yaml
include:
  - remote: https://raw.githubusercontent.com/bydarkpixel/gitlab-branch-counter/v0.1.1/templates/branch-counter.yml
```

You need GitLab 17.0 or newer and a runner that can run a container image.

Then let the job push. Choose one way:

**The job token** (GitLab 18.4 or newer). A Maintainer turns on **Settings > CI/CD > Job token permissions > Allow Git push requests to the repository** ([docs](https://docs.gitlab.com/ci/jobs/ci_job_token/#allow-git-push-requests-to-your-project-repository)). The job pushes with the rights of the person who started the pipeline. Such a push never starts a pipeline. The setting lets every job of the project push, not only this one.

**A project access token.** Create one with the role Developer and the scope `write_repository`, and save it as a masked CI/CD variable `BRANCH_COUNTER_TOKEN`. Do not mark the variable as protected, or pipelines of unprotected branches will not get it. Every job can read this variable.

## Use

Later jobs get `BUILD_NUMBER`:

```yaml
build:
  stage: build
  script:
    - echo "Building version 1.4.$BUILD_NUMBER"
```

A job with `needs` or `dependencies` gets the variable only if the counter job is in the list. With `dependencies: []` it gets nothing:

```yaml
package:
  needs: [build, branch-counter]
  script:
    - ./package.sh "1.4.$BUILD_NUMBER"
```

### Continue from another system

`start` is the first number of every branch that has no counter yet:

```yaml
include:
  - remote: https://raw.githubusercontent.com/bydarkpixel/gitlab-branch-counter/v0.1.1/templates/branch-counter.yml
    inputs:
      start: 500
```

### Set a counter by hand

Open the branch `build-counters` in GitLab. Each file in `counters/` belongs to one branch, and its second line is the exact name of that branch. The file name starts with the name too, as far as it has letters `a-z` and digits:

```
# "last" is the last number used on this branch. Edit it to move the counter.
branch release/1.4
last 41
pipeline 90210 41
```

Change `last` and commit. The next pipeline of `release/1.4` gets the number after it. If you set it lower, numbers are used again.

### Runner tags and other job settings

The job is called `branch-counter`. Add settings to it in your own file:

```yaml
branch-counter:
  tags: [docker]
```

It inherits only `tags` from your `default:` section, so your `before_script`, `image` and `cache` do not run in it.

## Inputs

| Input | Default | What it does |
| --- | --- | --- |
| `start` | `1` | the first number of a branch without a counter |
| `counter-branch` | `build-counters` | the branch that keeps the counters, made by the first job |
| `variable` | `BUILD_NUMBER` | the name of the variable for later jobs |
| `stage` | `.pre` | the stage of the counter job; it has to run before the jobs that use the number |
| `image` | `alpine/git:v2.54.1` | an image with git and a POSIX shell, for example from your own registry |
| `attempts` | `30` | how often to try when other pipelines take numbers at the same moment |

## Which pipelines get a number

| Pipeline | Number |
| --- | --- |
| Branch: push, schedule, manual, API, trigger | the next number of the branch |
| The same pipeline again (job retry) | the number it already has |
| Merge request | the next number of the source branch |
| Merge request from a fork, run in the fork | a counter in the fork |
| Merge request from a fork, run in your project | the job fails |
| Tag | no counter job |

- If one push starts a branch pipeline and a merge request pipeline, they are two pipelines and take two numbers. [`workflow:rules`](https://docs.gitlab.com/ci/yaml/workflow/) can stop the double pipeline.
- A child pipeline has its own pipeline ID. To use the parent's number there, pass `BUILD_NUMBER` with `trigger`, and leave the template out of the child.
- In a tag pipeline, a job with `needs` needs `- job: branch-counter` with `optional: true`.

## How it works

The job reads the file of your branch from `build-counters`, writes the next number and pushes one commit, without force. When another pipeline pushed first, GitLab rejects the push, and the job reads again and tries again after a short random pause. The number goes to later jobs as a [dotenv report](https://docs.gitlab.com/ci/variables/dotenv_variables/).

If no number can be saved, the job fails and shows the error from git. It never passes on a number that is not saved.

The job does not clone your repository. It only reads and writes `build-counters`, and it refuses to write to an existing branch that it did not make.

## Good to know

- A branch name with `$` does not work, and the job fails. The runner replaces `$NAME` in the branch name with the variable `NAME`, so a secret could end up in the counter branch. The job can check only the first 63 characters of a name.
- The job stops after 10 minutes. Set `timeout` on `branch-counter` to change it.
- A failed or cancelled pipeline keeps its number. Numbers only go up, but not every number becomes a release.
- Each file remembers the last 1000 pipelines of its branch. If you retry the counter job of an older pipeline, it gets a new number.
- A branch that is deleted and created again continues its old counter. Delete its file to start again. If you delete `build-counters`, all counters start again.
- The counter branch gets one commit for each new number.
- Anyone who may push to `build-counters` can change the numbers. If you protect the branch, allow everyone who runs pipelines to push to it, or the job fails for them. A wildcard rule for protected branches can match it too.
- A CI/CD variable called `BUILD_NUMBER` in the project or group wins over the number of this job.
- The dotenv variable is not available in `rules` or `workflow`.
- With another `stage` than `.pre`, the counter job alone is enough for a merge request pipeline, so you may get pipelines that you did not have before. `workflow:rules` can stop them.
- A project with only `.pre` and `.post` jobs gets no pipeline. You need at least one job in another stage.
- The commit has `[skip ci]` and is pushed with `ci.skip`. [Pipeline execution policies](https://docs.gitlab.com/user/application_security/policies/pipeline_execution_policies/) can override this for a push with an access token.
- [Push rules](https://docs.gitlab.com/user/project/repository/push_rules/) can reject the commit. Its author is `branch-counter`; set `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME` and `GIT_COMMITTER_EMAIL` to change it. The commits are not signed, so it does not work with "Reject unsigned commits".
- `include: remote` loads a file from GitHub each time a pipeline is created. Your GitLab server has to reach it. You can also copy the file into your repository and use `include: local`.
- A Windows installer (MSI) allows build numbers up to 65535. A counter for each branch grows much slower than the pipeline ID.

## Development

The script is in `src/branch-counter.sh`. GitLab gets it inside `templates/branch-counter.yml`:

```sh
scripts/build.sh                                  # after every change in src/
python3 -B -m unittest discover -s test           # real git, repositories on your computer
TEST_SHELL=dash python3 -B -m unittest discover -s test
shellcheck -s sh src/branch-counter.sh scripts/build.sh
```

## Help

Questions and bugs: [open an issue](https://github.com/bydarkpixel/gitlab-branch-counter/issues). If you want somebody to set this up for you, write to [DarkPixel](https://dark-pixel.com).

## License

MIT. This is an independent template, not made by GitLab.
