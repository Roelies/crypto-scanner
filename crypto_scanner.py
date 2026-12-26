name: Run Crypto Scanner

on:
  schedule:
    - cron: '*/5 * * * *'
  workflow_dispatch:

permissions:
  contents: write

jobs:
  run-crypto-scanner:
    runs-on: ubuntu-latest

    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Install dependencies
        run: |
          python -m pip install --upgrade pip
          pip install requests

      - name: Run crypto_scanner.py
        env:
          NTFY_TOPIC: ${{ secrets.NTFY_TOPIC_SCANNER }}
        run: python crypto_scanner.py

      - name: Save watchlist state
        run: |
          git config --local user.email "github-actions[bot]@https://github.com"
          git config --local user.name "github-actions[bot]"
          git add -A
          git diff --quiet && git diff --staged --quiet || (git commit -m "Update watchlist state" && git pull --rebase && git push)
