- `ci-passed` was green although a job never ran, for example a macOS job that
  ended with "The job was not acquired by Runner of type hosted even after
  multiple attempts", so an untested pull request could be merged. It is now red
  and names the job, and its log lists the result of each needed job. Each
  repository has to copy the new `ci-passed` job into its `ci.yml`; until then
  `check` reports "ci-passed differs from the pattern". (#200)
