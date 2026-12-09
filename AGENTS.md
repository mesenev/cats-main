# CATS repository instructions

## Deployment

- Transfer all work between development and production exclusively through repository commits. Never deploy by editing production files or copying working-tree changes outside git.
- Commit and push before deployment. Afterwards verify that production matches the pushed commit and has a clean `git status`; local configuration and generated artifacts must be untracked and covered by `.gitignore`.

## Problem packages

- In every CATS problem package, tests `1..k` must be exactly the statement's samples, in the same order and with identical input and answer.
- `<Sample rank="k">` must point at the same `tests/0k` files used by test `k`, and the `sample` testset must cover exactly tests `1-k`.
- Check and enforce this when authoring, editing, or retagging any package. Students should see a familiar statement sample fail first.

## Local d948 judge layout

- Since 2026-10-29, the local d948 judge runs from `~/d948-judge`, mounted as `/app`. It is a plain copy of this repository's `cats-judge/` subtree, not a git checkout, plus `compose.yml`, `.env`, and the compiled untracked `cmd/sp`.
- Judge configuration is mounted from `~/ya_disk/study/judge`; its `devenv.xml` and `autodetect.xml` are separate from this repository's versions. `~/d948-cats-main` no longer exists.
- Do not clone `cats-main` inside `~/d948-judge` or add a nested repository directory.
- To update d948, unpack the subtree over it, then recreate the judge only when it is idle:
  `git -C <cats-main clone> archive <sha> cats-judge | tar -x --strip-components=1 -C ~/d948-judge`
  Preserve `compose.yml`, `.env`, and `cmd/sp`.
- Never remove or replace a running judge's `/app` directory: every job it takes can fail and make the whole request UH, including portions handled by other judges.
- Local package judging uses the same live container. The CATS skill's `judge_local.sh` runs `judge.pl` through `docker exec` with `CATS_DIR=/tmp/lj`, a separate in-container root with its own lock, cache, and modules. It writes nothing into `~/d948-judge`.
