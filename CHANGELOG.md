# Changelog

## 0.2.4 — initial standalone distribution

- Native saved-project and profile read/write, model operations, native CLI slicing, G-code validation.
- Exact-version typed seam gap and wipe speed percentages.
- Explicit plate selection and native statistics export with duplicate JSON keys and XML DTD rejection.
- Reverify both published G-code/statistics hashes after linking; never delete another writer's output.
- Extract existing profile and startup validation helpers to remove the core workspace dependency.
- Existing attribution and upstream source catalogs retained.
- Experimental Orca live integration is a separate opt-in candidate, not part of this baseline.
