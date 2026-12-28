# A subshell, so that "exit", the trap and the variables stay out of the runner's own shell.
branch_counter() (
    set -eu
    export LC_ALL=C
    export GIT_TERMINAL_PROMPT=0

    newline='
'

    fail() {
        printf 'branch-counter: %s\n' "$*" >&2
        exit 1
    }

    is_number() {
        case $1 in
            '' | *[!0-9]* | 0?*) return 1 ;;
        esac
        [ "${#1}" -le 15 ]
    }

    for required in CI_SERVER_URL CI_PROJECT_PATH CI_PIPELINE_ID; do
        eval "[ -n \"\${$required:-}\" ]" || fail "$required is not set. Run this in GitLab CI."
    done
    CI_COMMIT_SHA=${CI_COMMIT_SHA:-}
    is_number "$CI_PIPELINE_ID" || fail 'CI_PIPELINE_ID is not a number.'

    start=${BRANCH_COUNTER_START:-1}
    store=${BRANCH_COUNTER_BRANCH:-build-counters}
    variable=${BRANCH_COUNTER_VARIABLE:-BUILD_NUMBER}
    attempts=${BRANCH_COUNTER_ATTEMPTS:-30}
    report=${CI_PROJECT_DIR:-.}/branch-counter.env
    rm -f "$report"

    is_number "$start" || fail "the input \"start\" must be a whole number, 0 or more."
    is_number "$attempts" && [ "$attempts" -gt 0 ] || fail 'the input "attempts" must be a whole number, 1 or more.'
    case $variable in
        '' | [0-9]* | *[!A-Za-z0-9_]*) fail 'the input "variable" may contain only letters, digits and "_".' ;;
    esac

    if [ -n "${CI_MERGE_REQUEST_SOURCE_BRANCH_NAME:-}" ]; then
        [ "${CI_MERGE_REQUEST_SOURCE_PROJECT_ID:-}" = "${CI_PROJECT_ID:-}" ] ||
            fail 'this merge request comes from a fork. Its branch name must not move a counter of this project.'
        branch=$CI_MERGE_REQUEST_SOURCE_BRANCH_NAME
    else
        branch=${CI_COMMIT_BRANCH:-}
    fi
    [ -n "$branch" ] || fail 'this pipeline has no branch (tag or detached ref), so it has no counter.'

    make_slug() {
        printf '%s' "$1" | tr '[:upper:]' '[:lower:]' | tr -cs 'a-z0-9' '-' | sed 's/^-*//; s/-*$//'
    }

    # The runner replaces "$NAME" inside a branch name with the variable NAME, which can be a secret.
    # CI_COMMIT_REF_SLUG is made by GitLab from the real name, so a different slug gives this away.
    if [ -n "${CI_COMMIT_REF_SLUG+set}" ]; then
        real_slug=$(make_slug "$CI_COMMIT_REF_SLUG")
        case $(make_slug "$branch") in
            "$real_slug") ;;
            "$real_slug"*) [ "${#branch}" -gt 63 ] || wrong_name=yes ;;
            *) wrong_name=yes ;;
        esac
        [ -z "${wrong_name:-}" ] ||
            fail 'the runner changed the name of this branch. Rename the branch: "$" in a name does not work here.'
    fi

    git check-ref-format "refs/heads/$store" || fail 'the input "counter-branch" is not a valid branch name.'
    [ "$store" != "$branch" ] || fail "\"$store\" holds the counters and cannot have a counter itself."

    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
    # A repository with SHA-256 has longer hashes and accepts only the same kind of commit.
    if [ "${#CI_COMMIT_SHA}" -eq 64 ]; then
        git init -q --bare --object-format=sha256 "$work/git"
    else
        git init -q --bare --object-format=sha1 "$work/git"
    fi

    # The token reaches git through the environment, never through the URL or the command line.
    if [ -n "${BRANCH_COUNTER_TOKEN:-}" ]; then
        export BRANCH_COUNTER_USER=branch-counter
        export BRANCH_COUNTER_PASSWORD="$BRANCH_COUNTER_TOKEN"
    else
        export BRANCH_COUNTER_USER=gitlab-ci-token
        export BRANCH_COUNTER_PASSWORD="${CI_JOB_TOKEN:-}"
    fi
    url=$CI_SERVER_URL/$CI_PROJECT_PATH.git

    : "${GIT_AUTHOR_NAME:=branch-counter}"
    : "${GIT_AUTHOR_EMAIL:=branch-counter@noreply.${CI_SERVER_HOST:-localhost}}"
    : "${GIT_COMMITTER_NAME:=$GIT_AUTHOR_NAME}"
    : "${GIT_COMMITTER_EMAIL:=$GIT_AUTHOR_EMAIL}"
    export GIT_AUTHOR_NAME GIT_AUTHOR_EMAIL GIT_COMMITTER_NAME GIT_COMMITTER_EMAIL

    counter_git() {
        git --git-dir="$work/git" "$@"
    }

    # The readable part may repeat between branches ("A/b", "a-b"); the hash of the exact name cannot.
    slug=$(printf '%s' "$branch" | tr '[:upper:]' '[:lower:]' | tr -cs 'a-z0-9' '-' | cut -c1-50 | sed 's/^-*//')
    file=counters/${slug:-branch}-$(printf '%s' "$branch" | counter_git hash-object --stdin)

    remote_git() {
        # shellcheck disable=SC2016
        counter_git -c core.hooksPath=/dev/null -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 \
            -c credential.helper= \
            -c 'credential.helper=!f() { test "$1" = get && printf "username=%s\npassword=%s\n" "$BRANCH_COUNTER_USER" "$BRANCH_COUNTER_PASSWORD"; }; f' \
            "$@" 2> "$work/error"
    }

    # Sets "tip" to the newest commit of the counter branch, or to nothing when the branch does not exist yet.
    fetch_tip() {
        tip=
        status=0
        remote_git ls-remote --exit-code "$url" "refs/heads/$store" > /dev/null || status=$?
        [ "$status" -ne 2 ] || return 0
        [ "$status" -eq 0 ] || return 1
        remote_git fetch -q --depth=1 "$url" "refs/heads/$store" || return 1
        tip=$(counter_git rev-parse FETCH_HEAD)
    }

    # Sets "number". Leaves "commit" empty when this pipeline already has its number.
    prepare_commit() {
        commit=
        history=
        last=
        rm -f "$work/git/index"

        if [ -n "$tip" ]; then
            counter_git cat-file -e "$tip:.branch-counter" 2> /dev/null ||
                fail "the branch \"$store\" exists but was not made by branch-counter. Choose another \"counter-branch\"."
            counter_git read-tree "$tip"
        fi

        if [ -n "$tip" ] && counter_git cat-file -e "$tip:$file" 2> /dev/null; then
            content=$(counter_git cat-file blob "$tip:$file" | tr -d '\r')
            last=$(printf '%s\n' "$content" | sed -n 's/^last[ =:]*//p' | sed 's/[ 	]*$//')
            is_number "$last" || fail "$file in \"$store\" needs exactly one line \"last <number>\". Fix it by hand."

            number=$(printf '%s\n' "$content" | sed -n "s/^pipeline $CI_PIPELINE_ID //p")
            if [ -n "$number" ]; then
                number=${number%%"$newline"*}
                is_number "$number" || fail "$file in \"$store\" has a broken line for this pipeline. Fix it by hand."
                return 0
            fi
            number=$((last + 1))
            history=$(printf '%s\n' "$content" | sed -n '/^pipeline [0-9][0-9]* [0-9][0-9]*$/p' | head -n 999)
        else
            number=$start
        fi

        blob=$(
            printf '# "last" is the last number used on this branch. Edit it to move the counter.\n'
            printf 'branch %s\nlast %s\npipeline %s %s\n' "$branch" "$number" "$CI_PIPELINE_ID" "$number"
            [ -z "$history" ] || printf '%s\n' "$history"
        )
        blob=$(printf '%s\n' "$blob" | counter_git hash-object -w --stdin)

        if [ -z "$tip" ]; then
            marker=$(printf 'Build counters of branch-counter, one file for each branch.\n' | counter_git hash-object -w --stdin)
            counter_git update-index --add --cacheinfo "100644,$marker,.branch-counter"
        fi
        counter_git update-index --add --cacheinfo "100644,$blob,$file"
        tree=$(counter_git write-tree)
        # No branch name in the message: GitLab reads "#1" and "@name" in commit messages.
        commit=$(counter_git commit-tree "$tree" ${tip:+-p "$tip"} -m "branch-counter: $file is $number [skip ci]")
    }

    random_pause() {
        limit=$1
        [ "$limit" -le 4 ] || limit=4
        random=$(od -An -N2 -tu2 /dev/urandom | tr -d ' ')
        sleep $((random % (limit + 1)))
    }

    attempt=0
    stuck=0
    previous=none
    reserved=

    while [ "$attempt" -lt "$attempts" ]; do
        attempt=$((attempt + 1))

        if fetch_tip; then
            prepare_commit
            if [ -z "$commit" ] || remote_git push -q -o ci.skip "$url" "$commit:refs/heads/$store"; then
                reserved=$number
                break
            fi
            # A push that fails while nobody else moves the branch is not a race.
            if [ "$tip" = "$previous" ]; then stuck=$((stuck + 1)); else stuck=1; fi
            previous=$tip
        else
            stuck=$((stuck + 1))
        fi

        [ "$stuck" -lt 5 ] && [ "$attempt" -lt "$attempts" ] || break
        printf 'branch-counter: attempt %s did not work, trying again.\n' "$attempt"
        random_pause "$attempt"
    done

    if [ -z "$reserved" ]; then
        sed 's#://[^/@ ]*@#://***@#g' "$work/error" >&2
        printf '%s\n' \
            'branch-counter: to push with the job token, turn on Settings > CI/CD > Job token permissions >' \
            '"Allow Git push requests to the repository", or set the variable BRANCH_COUNTER_TOKEN.' >&2
        fail "no number was reserved after $attempt attempts."
    fi

    printf '%s=%s\n' "$variable" "$reserved" > "$report"
    printf 'branch-counter: %s=%s for branch %s (%s in "%s")\n' "$variable" "$reserved" "$branch" "$file" "$store"
)

branch_counter
