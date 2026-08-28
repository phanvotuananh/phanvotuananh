"""Starter files written by ``omdq init-config``."""

STARTER_CONFIG = '''# omdq rules
# The rule: one column name carries exactly one description.

matching:
  # How strictly two column names count as the same name.
  #   exact             CustomerId and customerid are different names
  #   case_insensitive  they are the same name          (default)
  #   canonical         customer_id, customerId and "Customer ID" are all one name
  name_match: case_insensitive

  # How strictly two descriptions count as the same text.
  #   exact    byte for byte
  #   trimmed  ignore surrounding and repeated whitespace
  #   loose    also ignore case, markdown, HTML and trailing punctuation  (default)
  desc_match: loose

  # Descriptions that differ but score at or above this are reported as
  # conflict_wording rather than conflict_semantic. Lower it to treat more
  # differences as cosmetic.
  similarity_threshold: 0.90

# Where a column name has to be unique: global, service, database or schema.
scope: global

# A name seen fewer times than this is not judged. Set to 1 to also flag
# columns that appear in a single table.
min_occurrences: 2

# Report columns that have no description at all.
report_missing: true

# Text that looks like a description but is not. Matched loosely.
placeholders:
  - TBD
  - TODO
  - n/a
  - none
  - "-"
  - no description
  - chua co mo ta
  - dang cap nhat

ignore:
  # Generic names that legitimately mean different things per table.
  columns:
    - id
    - name
    - status
    - type
    - value
    - created_at
    - updated_at
    - _*
  # Glob patterns on the table's fully-qualified name.
  tables:
    - "*.tmp_*"
    - "*.stg_*"
    - "*_bak"
  services: []

# Only look at these, if set. Same glob syntax as ignore.
include:
  tables: []
  services: []

# Approved wording. A column name listed here must use exactly this text;
# anything else is reported as glossary_mismatch, even if every table agrees
# on a different wording.
glossary: {}
# glossary_file: glossary.yaml

# How many example tables to keep per distinct description.
max_sample_tables: 5

# Statuses that make the run exit non-zero.
fail_on:
  - conflict_semantic
  - conflict_wording
  - glossary_mismatch
'''
