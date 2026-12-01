# Pull requests and releases

Open separate pull requests for independent changes. For changes that cross the API boundary, agree on the request, result, and error contract and test the complete user flow.

Before merging a pull request:

1. Wait for the Python and browser checks and the Docker installer smoke test.
2. Verify that both Code Review and Security Review are completed for the current PR head in Codex Review Summary. To request a missing or outdated review, comment `@codex review` or `@codex security review`.
3. Confirm each finding against the implementation. Fix confirmed issues, record the evidence for any dismissal in the discussion, and request both reviews for the new head after pushing fixes. Resolve each discussion after checking the follow-up.

When reviewing a change, check the boundary between the owner session and client API keys. Check that logs exclude credentials, recordings, and transcripts, and that failures and cancellations release subprocesses and temporary files.

For deployment changes, test the affected installation profile. For UI changes, include desktop and mobile evidence in the PR. Before publishing a release, verify the integrated revision and complete the affected production smoke checks.

[Codex Code Review](https://developers.openai.com/blog/custom-code-review-rules-for-codex) · [Codex Security Review](https://developers.openai.com/blog/building-security-review-into-your-sdlc-with-codex-security)
