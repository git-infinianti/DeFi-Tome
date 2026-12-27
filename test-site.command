#!/bin/sh
# DeFi Tome test site for Mac: double-click to start it. Guide: .github/docs/TEST_SITE.md
sh "$(dirname "$0")/test-site.sh" "$@"
printf 'Press Return to close. '
read -r _
