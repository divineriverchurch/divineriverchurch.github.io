import sys
sys.path.insert(0, '.')
from scripts.import_annual_planner import import_from_csv, print_classification_summary

result = import_from_csv(dry_run=True)
print_classification_summary(result)