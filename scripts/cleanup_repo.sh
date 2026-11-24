#!/usr/bin/env bash
# Untrack files that should never have been committed. Files stay on disk.
set -e
git rm -r -q --cached --ignore-unmatch -- \
  $(git ls-files | grep -E '\.pyc$') \
  celerybeat-schedule celerybeat-schedule-shm celerybeat-schedule-wal \
  .vscode \
  research/benchmarking_eval/results research/farm_analytics_eval/results \
  research/feed_recommendation_eval/results research/growth_model_eval/results \
  research/recurring_detection_eval/results
git status --short | head -20
echo "Now review, then: git commit -m 'Untrack generated files'"
