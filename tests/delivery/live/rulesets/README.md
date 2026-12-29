# R10 local ruleset inputs

`render.py INPUT.json NEW_DIRECTORY` produces three GitHub repository ruleset API request bodies. It only writes local files and refuses to overwrite an existing output. Supply actual values per repository, for example this **shape** (the values are intentionally absent):

```json
{
  "app_id": null,
  "required_checks": [{"context": "", "integration_id": null}],
  "non_olympus_bypass_actors": []
}
```

Replace `app_id` with the App's actual positive numeric integration ID, and each required check with its real nonempty context. Include `integration_id` only when the check producer's actual ID is known. The owner must explicitly review the bypass list: each entry has `actor_type`, `actor_id`, and `bypass_mode` as documented by GitHub. An empty list restricts all actors. Existing protections are not modified by this renderer; capture and review all existing repository and organization rulesets and branch protection before applying new ones. Never replace or delete an existing protection as a shortcut. Rulesets layer with existing rules, which may prevent the intended merge.

The scope ruleset restricts creation, updates and deletion outside `olympus/**` and `main`. GitHub rulesets restrict *all* actors except their bypass actors; they cannot select only the App. Therefore the owner must decide which actors need bypass and confirm the App cannot inherit one through a role or other actor. The `main` exclusion avoids this ruleset defeating the separate pull-request bypass. The main pull-request rule grants the App a `pull_request` bypass only; the checks rule has no bypass at all and requires at least one check plus strict up-to-date status. These local bodies cannot prove effective permissions, actor membership, effective rules, availability on the repository's plan, or behavior. Keep automatic merge disabled. Existing policies must remain active and be reviewed for conflicting or broader bypasses.

Before either target repository is changed, obtain the owner's approval and run in the owner-approved test repository with its actual inputs. Record sandbox repository and approval, ruleset IDs and exact effective policies, commit and PR IDs, checks and their source, timestamps and observed results for: an up-to-date passing PR merged by the App; the App's denied direct push to `main` and non-`olympus` branch; and a PR with a failed required check denied. Also test creation/update/deletion outside the allowed prefix and representative single-level and nested `olympus/` branches. Do not mark an unobserved trial as passing. Record prior settings and rollback instructions before any approved change. After installation, independently record the actual App installation repository list and confirm it is exactly `HeliosPersonal/olympus` and `HeliosPersonal/infrastructure-helios`; Constant Learning is deferred to T13. Store no token or private key in evidence.

GitHub documents [ruleset API parameters](https://docs.github.com/en/rest/repos/rules), [bypass scope and branch patterns](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository), and [how rulesets layer](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/about-rulesets).
