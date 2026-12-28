# Sign off your commits

By signing off, you certify that you have the right to submit your contribution
under the project's license. You also acknowledge that the contribution and your
sign-off, including your name and email, are public and may be kept indefinitely.
Read the [Developer Certificate of Origin (DCO)](https://developercertificate.org/)
before signing off.

## Make your first commit

After staging your changes, add `-s` to `git commit`. Replace the example message
with a description of your change.

```bash
git commit -s -m "docs: clarify installation steps"
```

Git adds a line like `Signed-off-by: Alex Lee <alex@example.com>` to the commit
message using your Git name and email. Run `git log -1` to check that the line
is present and the details are correct. Use `-s` for each commit you sign off.

## Fix a missing sign-off

If you forgot to sign off your latest commit and haven't pushed it yet, check
`git status` first. If you have no staged changes, run the following command.

```bash
git commit --amend --signoff --no-edit
```

This replaces the latest commit and keeps its message. Check the sign-off with
`git log -1` before pushing.

If the commit is older or already pushed, ask in the project's
[Discord channel](https://discord.gg/hjUhu33uAn) for help before rewriting
history, especially if others use the branch.
