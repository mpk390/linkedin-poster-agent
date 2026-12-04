# LinkedIn Poster Agent

The current plan is two Dot-prepared drafts, for **8:00 AM and 7:00 PM IST**, with review at **7:50 AM and 6:50 PM IST**. Each exact poster and caption requires its own approval. Auto-publishing is **not connected**.

The old Gemini/Buffer cron is retired. It cannot queue a post or copy a poster into this public repo. Use [the direct publisher guide](DIRECT_LINKEDIN.md) for the dry-run checks and remaining connection requirements.

```sh
python3 -m unittest discover -s tests -v
```

The tests use synthetic content. Never put a real poster, signed approval, token, or private receipt in this public repository or in an Actions artifact.
