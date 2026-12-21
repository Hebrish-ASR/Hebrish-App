**1.057: clean-up repairs itself when one of its files goes missing.**

- Fixed (Windows): transcribing a recording could get stuck behind a "llama-server-impl.dll was not found" message when a file of the clean-up add-on had disappeared from the computer. Hebrish now notices, downloads the missing file again and carries on. If it can't (no internet, for example), you get the transcript without clean-up.
- The same repair covers the title and Transform models, on Windows and Ubuntu.
- Downloads: [hebrish.app/download](https://hebrish.app/download).
