# Direct LinkedIn publisher (not enabled)

The separate publisher in `app/direct_linkedin.py` consumes the exact caption and PNG authorized by a trusted approval service. It does not generate content, use Buffer, or commit media. The existing Daily LinkedIn Poster GitHub workflow is legacy; leave its `ENABLE_PUBLISH` setting off.

This change does not connect the Dot approval button to a live publisher. The no-secret CI tests use synthetic content and mock LinkedIn; they cannot publish. An actual profile check and a private bridge are required before enabling live runs. Do not upload private drafts, approval bundles, credentials or receipts to this public repository, run artifacts, or public URLs. An ephemeral runner's filesystem is not a suitable production receipt ledger.

## Contract for a future private runner

The trusted Dot approval side must verify the owner's actual response to the exact draft and recheck that it has not been superseded or skipped. It then signs a JSON bundle (see tests for schema) using HMAC-SHA256 with a random shared key of at least 32 bytes. The signature binds the destination app-scoped subject ID, exact caption, PNG SHA-256, approval response ID, date, slot, and approval time. The signer and runner keep the key private. Provide the bundle and PNG via an authorized private handoff, not a workflow dispatch input.

The runner needs a LinkedIn member token with `openid`, `profile`, and `w_member_social`, plus an independently verified expected subject and a private persistent ledger. Run a read-only identity test and verify ownership before activation. The production credential must be available to that runner securely; a GitHub Actions secret is not readable from Dot or a separate host.

By default the CLI validates the signed inputs offline. Only an explicit `--publish` plus `DOT_LINKEDIN_ENABLE_LIVE=1` allow live API calls. It accepts approvals from the ten minutes immediately before 08:00 or 19:00 Asia/Kolkata and will only attempt publishing during the specified minute. Failed or ambiguous attempts are not automatically retried. Reconcile in LinkedIn before manual recovery. Record a published status in the Sheet only after the returned receipt contains the LinkedIn post URL. Wire failure notifications and sheet updates on the Dot side before activation.

```
python3 -m unittest discover -s tests -v
```

References: [LinkedIn Images API](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/images-api), [Posts API](https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api), [OpenID Connect](https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2).
