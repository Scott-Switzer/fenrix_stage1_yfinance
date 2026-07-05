# GitHub Publish Checklist

Run these checks before publishing:

```bash
git status
git remote -v
gh repo view --json nameWithOwner,visibility,url
```

If the repo is not public yet:

```bash
gh repo create fenrix_stage1_yfinance --public --source=. --remote=origin --push
```

If the repo already exists:

```bash
git add .
git commit -m "Make Stage 1 yfinance toolkit teammate friendly"
git push
```

Warnings:

- Do not commit raw data outputs unless explicitly intended.
- Prefer committing code, README, templates, and docs only.
- Keep `out_stage1*/` in `.gitignore`.
