# Security

Last updated 2026-12-29, for version 1. For the owner and for people who are thinking about using the product.

**Read this first.** The testing described here was done by AI agents inside this project. It was **not an outside audit**, and no human security specialist has reviewed the result. The agents attacked only this repository, on one Windows computer, with fake secrets and a fake GitHub. Nothing here is a certificate or a guarantee.

**The short version.** Version 1 is for one person on their own computer, with nothing sent to GitHub by default. Used that way, every hole we found is repaired, within the limits listed under "Open risks". It is **not** ready to be hosted, to serve several customers, or to run a customer's tests.

In this document, "the gate" is the set of checks every patch must pass before it can go anywhere.

## What we trust, and what we do not

| We do not trust | So |
|---|---|
| The code, file names and settings in a customer's repository | We read them as text. We never import, install, build or lint them, and never run `git` on them |
| API descriptions, SDK packages and changelogs from providers | They are size-limited, parsed in a separate process, must show which package and version they are, and cannot start a fix without a person's approval |
| The AI model, both the one that writes edits and the one that reviews them | It has no tools, no keys and no network. Its edits must pass the same gate as everything else. It can lower our confidence, never raise it |
| Other web pages in your browser | The dashboard refuses their requests |
| Text on GitHub, such as commit messages and other people's pull requests | We accept a commit as ours only with a seal that needs the app's private key |

| We do trust | Because, or with this limit |
|---|---|
| You, and every program that runs under your computer account | There is no login. Such a program can already read your files |
| Our own example repositories | Their tests really run on this computer. A fingerprint of every file must match first |
| Python, Node.js, the operating system and our pinned packages | We fix exact versions and hashes, but we have not reviewed their code |
| Anthropic, if you turn the model on, and GitHub, if you turn publishing on | Both are off by default. The model provider then sees the code around each affected call |

## The controls, and the test that proves each

Tests are in `backend/tests/` unless a path is given. "Proves" means that the test fails if the control breaks in the ways we thought of.

### A person decides

| Control | Test |
|---|---|
| The product cannot merge, update or delete code on GitHub. The allowed requests are a closed list | `publish/test_routes.py`: `test_the_route_list_is_closed`, `test_no_route_can_merge_update_or_delete_code` |
| It can only create branches that start with `sma/` | `test_only_our_refs_can_be_created` |
| No fix without your approval, tied to the exact text of the change | `core/test_api.py`: `test_stale_fingerprint_is_409_and_saves_nothing` |
| A guessed rename needs its own confirmation | `test_held_inferred_rename_without_the_tick_survives_no_combination` |
| Withdrawing approval, or using the kill switch, stops the very next write to GitHub | `test_ser_2_a_rejection_during_delivery_stops_the_push`, `test_held_kill_switch_flicked_on_and_off_stops_the_next_write` |
| Publishing needs every switch on at once | `publish/test_delivery.py`: `test_each_switch_alone_stops_publishing` |
| A web page cannot add a folder or widen permissions | `test_held_the_api_cannot_widen_or_move_a_repository` |

### The gate and the model

| Control | Test |
|---|---|
| The model gets outside text only as data, and has no tools | `test_outside_text_reaches_the_model_only_as_json_data`, `test_request_has_explicit_settings_and_no_tools` |
| A fully hostile model has no effect | `llm/test_malicious_model.py`: `test_hostile_reply_has_no_effect`, `test_a_hostile_reviewer_cannot_raise_the_label` |
| An edit that the model wrote may only make the approved change, at the approved place | `safety/test_narrow.py`; `test_lead_gate.py`: `test_the_gate_reports_the_edit`, `test_no_patch_is_delivered`; `test_round3_gate.py`: `test_an_edit_that_does_more_is_refused`, `test_a_model_edit_that_does_more_is_not_delivered` |
| Correct model edits still pass, and what the rule wrongly refuses is written down | `evals/test_ordinary_edits.py`: `test_an_ordinary_edit_passes`, `test_what_the_rule_leaves_to_a_person` |
| An edit may not add a new process, file or network ability, a new address, a weaker TLS check, or hidden text | `safety/test_abilities.py`, `safety/test_gate.py`: `test_forbidden_python`, `test_forbidden_typescript` |
| Continuous integration, tests, build files and settings are never edited | `safety/test_paths.py`: `test_files_that_are_never_edited` |
| Credentials are looked for in code before it goes to the model, and in the patch and pull request | `safety/test_redact.py`: `test_a_secret_is_found_however_it_is_assigned`; `publish/test_compose.py`: `test_secret_in_outgoing_text` |
| Hostile text in a pull request stays inert | `publish/test_compose.py`: `test_hostile_text_is_inert_everywhere` |
| A spending limit is reserved before each model call | `test_worst_case_is_reserved_before_anything_is_sent` |

### Reading files

| Control | Test |
|---|---|
| Links, odd paths, colliding names and secret files are left out and listed | `safety/test_snapshot.py`: `test_every_omission_is_recorded`, `test_links_to_folders_are_not_followed` |
| A second name (hard link) of a secret file in the folder does not bring it in | `safety/test_snapshot.py`: `test_every_name_of_a_secret_file_is_left_out` |
| The code read together has a limit, for Python and for scripts | `scan/test_scan.py`: `test_scripts_are_limited_together`; `test_r3_last_repairs_9_scripts_have_a_limit_on_their_total_size` |
| Archives have limits on size, count and names | `test_unsafe_archives_fail_the_run`, `test_decompression_bomb_is_stopped` |
| API descriptions cannot expand without limit or load other files | `detect/test_load.py`: `test_yaml_alias_bomb_is_refused`, `test_reference_outside_the_file_is_refused` |
| They are parsed in a process that we can stop, without our secrets | `detect/test_isolate.py`: `test_time_limit_kills_the_child`, `test_environment_has_no_secrets` |
| A file must show that it is the requested package in the requested version before anything is compared. If not, detection stops and nothing is saved | `detect/test_identity.py`: `test_any_other_artifact_is_refused_and_not_saved`, `test_identity_comes_before_the_diff`, `test_an_unpinned_github_file_is_refused` |
| A package is refused if npm or pip would read another version in it than we do, as far as we know their rules (open risk 30) | `security/test_p0_1_identity.py`: `test_idn_1_npm_reads_another_package_json`, `test_idn_7_a_wheel_that_pip_refuses`, `test_idn_8_npm_drops_a_drive_letter`, `test_idn_9_a_wheel_entry_with_a_second_name`, `test_idn_10_other_ways_to_install_over_the_metadata`; `detect/test_tarball.py`: `test_what_readers_disagree_about_is_refused` |
| A wheel is refused if pip would put other code over the code that we compare | `security/test_p0_1_identity.py`: `test_idn_14_pip_installs_other_code_than_we_compare`; `detect/test_identity.py`: `test_a_wheel_that_installs_other_code_than_we_compare` |
| An API description is refused if it states its identity twice, or holds something that we know YAML readers understand differently | `security/test_p0_1_identity.py`: `test_idn_2_a_line_break_only_in_yaml_1_1`, `test_idn_3_an_identity_stated_twice_behind_a_merge_key`, `test_idn_4_a_title_from_another_place_in_the_file`, `test_idn_11_a_key_that_is_an_object`, `test_idn_12_more_characters_that_only_some_yaml_readers_know` |
| A server address must be the one in our catalog, and a path must fit behind it | `detect/test_identity.py`: `test_servers_that_do_not_fit`; `security/test_p0_1_identity.py`: `test_idn_13_a_server_whose_paths_go_nowhere` |
| Everything in a release comes from the bytes that were checked, also if a file is swapped meanwhile | `security/test_p0_1_identity.py`: `test_held_a_swap_before_the_child_reads`, `test_idn_5_oasdiff_reads_a_file_nobody_checked` |
| A complete GitHub description is never compared with an excerpt | `security/test_p0_1_identity.py`: `test_idn_6_a_full_file_against_an_excerpt` |
| What the files proved is part of the release ID and of every fingerprint, so an approval does not carry over to other files | `detect/test_identity.py`: `test_identity_changes_the_release_and_every_fingerprint` |
| A release saved before this check cannot be approved or run, and is kept | `core/test_outdated.py`: `test_it_cannot_start_a_run`, `test_its_changes_cannot_be_approved`, `test_a_waiting_run_ends_with_a_reason` |
| Downloads come only from listed provider hosts | `detect/test_fetch.py`: `test_other_hosts_are_refused`, `test_held_a_redirect_is_never_followed_and_no_token_leaves` |
| The TypeScript worker reads nothing from disk | `test_the_worker_reads_nothing_from_disk_and_names_stay_data` |
| A file that crashes a parser cannot stop the product at every start: after the second crash in one stage the run ends. A normal stop does not count | `core/test_pipeline.py`: `test_a_stage_that_kills_the_process_twice_ends_the_run`; `test_r3_last_repairs_6_a_normal_stop_is_not_counted_as_a_crash` |

### Running tests

| Control | Test |
|---|---|
| Off by default, and only for our own examples, matched by fingerprint | `test_held_trees_that_only_look_like_a_fixture_are_refused`, `test_held_content_changed_between_the_hash_and_the_run_does_not_run` |
| Tests start without our keys and settings | `test_held_settings_of_our_own_process_do_not_reach_a_test_run` |
| When time is up, their child processes stop too | `verify/test_runner.py`: `test_timeout_kills_the_whole_tree`, `test_held_a_test_cannot_start_a_process_outside_the_job` |

This is **not a sandbox**. It limits accidents. Test code runs with your rights and can use the network.

### The dashboard and GitHub

| Control | Test |
|---|---|
| The server accepts only this computer, its own pages and requests with our header | `core/test_api.py`: `test_wrong_host_is_refused`, `test_cross_site_fetch_is_refused`, `test_every_write_needs_the_client_header`; `test_held_raw_requests_cannot_get_past_the_header_checks` |
| It refuses to listen on an outside address | `test_serve_refuses_an_outside_address` |
| Every answer has strict security headers, errors too | `test_security_headers_are_on_every_answer`, `test_ser_8_security_headers_are_on_unexpected_errors_too` |
| Web code cannot insert raw HTML | `frontend/src/app/banned-patterns.test.ts` |
| The development server refuses other sites and network paths | `frontend/src/dev/guard.test.ts`, `test_re2_6_a_web_page_cannot_make_the_dev_server_open_a_network_share` |
| A GitHub token covers one repository, has the least rights, and is revoked after use | `test_token_is_narrow_and_kept_out_of_urls`, `test_token_with_more_rights_than_asked_is_not_used` |
| Tokens and keys do not reach errors, the database, saved files or logs | `test_held_token_and_key_reach_no_error_database_artifact_or_log` |
| One branch and one pull request, whatever fails | `test_failure_around_every_write`, `test_every_write_fails_once_in_a_row` |
| Strangers' pull requests cannot hide ours | `test_ser_6_pull_requests_of_strangers_cannot_hide_ours`, `test_r3_last_repairs_5_two_equal_readings_can_both_miss_ours` |
| Every dependency has a fixed version and hash | `test_held_every_dependency_is_pinned_by_hash`; `safety/test_ci.py`: `test_workflows_are_least_privilege_and_pinned` |

### Honest results

| Control | Test |
|---|---|
| A check that did not run is never shown as passed | `test_check_that_did_not_run_is_never_shown_as_passed` |
| A test run that was cut short or renamed proves nothing | `test_held_code_that_stops_or_renames_tests_does_not_pass` |
| A scan that skipped a file cannot claim to be complete | `test_held_a_complete_report_cannot_hold_a_skipped_file` |
| Code in a kind of file we do not read is listed | `scan/test_scan.py`: `test_code_in_files_we_do_not_parse_is_listed`, `test_code_in_utf_16_is_read_or_listed` |
| A Python line counts as run only if its statement finished without an error | `test_held_no_other_way_to_fail_counts_as_executed`, `test_r3_last_repairs_1_a_call_that_was_cancelled_did_not_run` |
| A script that Node would refuse to load is not delivered | `tsworker/test/loads.test.mjs`, `test_r3_last_repairs_4_mistakes_that_only_node_reports` |

## What was attacked, and what held

There were three rounds.

1. Four agents attacked: the model and patches; files and parsers; the server and delivery; and test execution and honest results. The holes were repaired.
2. Two other agents attacked those repairs. Their findings were repaired too.
3. **Both rounds had missed a gap that the lead agent then found.** The gate only asked whether an edit brought in something new. A hostile model could misuse what the file already held: send a password that was already in a variable, turn an `if` around, change an amount, or delete a check. A new rule was added for this. Two more agents then attacked that rule and the repairs of round two, and found 22 more problems. These are repaired.

**No other agent has attacked the last repairs.** The agent that made them checked them with the attackers' tests, new tests, random changes to correct edits, and the full test suite. Both later rounds found something in the repairs before them, so expect that more is left.

These attacks failed, beyond the tests in the tables above:

- Hidden characters, plain hostile addresses and direct dangerous calls in an edit: `test_held_hidden_unicode`, `test_held_contiguous_evil_url`, `test_held_contiguous_dangerous_python_calls`.
- Archive headers that swap a safe path for another, disguised folder names, and packages that lie about their size: `test_a_pax_header_cannot_replace_a_safe_path`, `test_unicode_twins_and_disguised_folders_are_left_out`, `test_wheel_that_lies_about_its_size`.
- About 1,500 odd web addresses that two programs might read differently: `test_no_address_reads_as_another_host`.
- Moved conditions, swapped values, other recipients, changed `await`, and code moved between blocks in a model edit: `test_held_an_edit_that_does_more_is_refused`.
- A copied or changed commit seal: `test_held_a_seal_fits_one_commit_only`.
- Two programs on one data folder: `test_held_only_one_process_runs_jobs_and_a_dead_one_frees_the_folder`.
- Broken or oversized request bodies: `test_held_malformed_bodies_are_refused_and_change_nothing`.
- Other spellings of a path on the server: `test_held_no_spelling_of_a_path_leaves_the_built_files`.
- A repository name that now belongs to someone else, and a main branch that keeps moving: `test_held_a_name_that_moved_to_another_repository_gets_nothing`, `test_held_a_base_branch_that_keeps_moving_gives_no_push`.
- Planted settings files above the work folder: `test_held_files_above_the_work_folder_reach_no_fixture`.

## What was found and repaired

The first round found 36 problems: 1 critical, 8 high, 13 medium and 14 low. The second round found 10 more in or near the repairs: 3 medium and 7 low. The third found 22: 4 high, 6 medium and 12 low. That is 68 in three rounds, and the lead's own gap comes on top. All have been repaired, with limits where noted. Each has a test in `backend/tests/security/` that failed before the repair. The lead added three smaller points about unclear results, which are repaired too.

Two further rounds attacked only the check of what a file proves about itself. They found 7 problems each, `idn-1` to `idn-14`. In many of them another program found a different version in a file that we accepted. All are repaired, each with a test in `security/test_p0_1_identity.py`. No other agent has attacked the repairs of `idn-8` to `idn-14`.

**The most serious one** (`mod-1`): a hostile model edit could hide an import from the gate, and then ran on this computer when our own example tests were started. It needed a model key, permission for the model, and test execution switched on. The gate now reads code as tokens and allows only known abilities. Before, it searched for forbidden words.

**The one that two rounds missed** (`lead-gate`): a model edit could do harm with only what the file already held. The new rule works the other way round. It compares the file before and after, statement by statement, and refuses every difference that the approved change does not state. When it cannot tell, it refuses. It covers edits that the model wrote. Edits made by our own fixed rules are checked by the older half of the gate only.

| ID | Problem | Severity |
|---|---|---|
| `mod-1` | Hidden import in a model edit ran code on this computer | Critical |
| `mod-1-ctor`, `mod-2`, `mod-3` | Edits could build code from split text, switch off TLS checks, or send data to a split address | High |
| `mod-6` | Credentials written in common ways were not recognised | High |
| `lead-gate` | A model edit could misuse values, functions and conditions that the file already held | Not rated; we treat it as high |
| `r3-gate-1` to `r3-gate-4` | The new rule accepted some edits that did more than the approved change | High |
| `fil-1` | A 4 KB Python file could crash the program, again at every start | High |
| `fil-2`, `fil-4` | Special addresses or a submodule file froze the program | High |
| `ser-1` | Any web page could make the server open a Windows network share. We expect Windows to send sign-in data when that happens | High |
| `fil-3`, `fil-5` to `fil-8` | Other input used too much time or memory | Medium |
| `fil-10`, `exe-3`, `re2-5` | A scan said "complete" although it had not read a file that uses the API | Medium |
| `ser-2`, `ser-3`, `ser-4` | A late rejection, other content on GitHub, or withdrawn permission was not respected | Medium |
| `exe-1`, `exe-4` | Planted settings, or a name in an API description, ran as code during our own tests and benchmark | Medium |
| `exe-2`, `re2-2` | A file that cannot be loaded passed the "parses" check | Medium |
| `re2-6` | The same as `ser-1`, in the development server | Medium |
| `r3-gate-5` to `r3-gate-10` | The same rule: arguments left in the old order, wrong imports, a changed sign, factor or time, or a condition that no longer stops | Medium |
| `fil-9` | A folder swapped while we read it | Low |
| `ser-5` to `ser-9` | Missing records of a push, strangers' pull requests hiding ours, a queue without limit, missing headers, tokens in errors | Low |
| `exe-5` to `exe-7` | The benchmark ignored a switch, passed without cases, and counted skipped tests | Low |
| `exe-8` to `exe-10`, `re2-3`, `re2-7`, `re2-10` | Failed, repeated or expected-to-fail tests, or an unclear objection, looked like good evidence | Low |
| `exe-11`, `re2-1` | `node` could be started from the current folder | Low |
| `exe-12` | Some credential files could have been committed by mistake | Low |
| `re2-4` | A repair refused test suites with many skipped tests | Low |
| `re2-8`, `re2-9` | A changing list could hide our pull request, and a copied message made other content look like ours | Low |
| `r3-gate-11`, `r3-gate-12` | The same rule: a moved line break or comment | Low |
| `r3-last-repairs-1`, `-10` | A cancelled call counted as run, and a test that uses Python's profiler failed because of us | Low |
| `r3-last-repairs-2`, `-3` | Code in UTF-16 files, shell scripts and Makefiles was not listed, and harmless data files were | Low |
| `r3-last-repairs-4` | Some scripts that Node refuses passed the "parses" check | Low |
| `r3-last-repairs-5` | A stranger could still arrange the list so that our open pull request was missed | Low |
| `r3-last-repairs-6`, `-7` | Two normal stops ended a healthy run, and two programs starting on a new folder could fail | Low |
| `r3-last-repairs-8` | A hard link brought in a secret file under a harmless name | Low |
| `r3-last-repairs-9` | The total size of scripts was not limited | Low |

## Open risks

**In the design**

1. **There is no sandbox.** Example tests run with your rights and can use the network. If a hostile edit ever passes the gate while test execution is on, it runs on this computer. The gate has been beaten more than once already. Keep test execution off unless you need it.
2. **A pull request can run in your CI before anyone merges it,** possibly with your CI secrets. A draft pull request should not be assumed to prevent this. Only the gate stands before it.
3. **Anyone who can use your computer account can use the dashboard.** They can approve changes and read results.
4. **Data on disk is not encrypted.** The `.sma` folder holds copies of the code we read. No command deletes it. Your model key is in the environment, and the GitHub app key is a file.
5. **The model can be fooled.** We rely on the gate, and the gate reads code without running it.
6. **Do not start `sma` from a folder you do not trust.** `python -m` loads Python files from the current folder first.

**In what the gate and the scan can see**

7. **The gate checks what an edit touches, not whether the result is right.** It cannot tell that a plausible value is the wrong one:
   - which item of a list is meant, or whether the first, lowest or highest is right, when the provider moved a field into a list;
   - the unit of an amount or a time, unless the provider's field name or type says it. An amount in dollars that the new field wants in cents can pass;
   - that a value should have been converted, when the edit passes it on as it was;
   - what an SDK argument means, when we know only its type or its place;
   - whether the provider's description, which a person approved, is itself correct.

   A person must read every AI-written line. It is marked as such and never makes a fix `verified`.
8. The rule for model edits also refuses correct ones. Of 38 correct or arguable edits that we wrote ourselves, it refused 13: 6 of the 22 we used while building it, and 7 of 16 written afterwards. **No real model was used,** so we do not know the figure in practice. A refused site is reported to you and not changed.
9. A credential split over several pieces of text is not found. A test records this gap: `test_gap_mod6_secret_split_across_strings_is_not_found`.
10. We list files that name the API and that we could not read. A call that we never noticed cannot be listed. Commands in a `.yml` or `.json` file are noticed only for a few tools, such as `curl` and `wget`, or when they import the SDK. Commands in documentation, text, log, XML and other data files are not noticed. For an SDK, a file of another kind is listed only if it imports the package or starts with the name of a Python or Node program.
11. A hard link to a secret file is noticed only if the secret name is in the same repository folder, outside folders such as `.git` and `node_modules`. A link to a secret file elsewhere on the disk looks like any other file. Only someone who can already write in the folder can make one.
12. For JavaScript and TypeScript, a changed line counts as run by a test even if it only ended in an error. A JavaScript fix can therefore be labelled `verified` when the new call never succeeded. The check says so. For Python this is repaired.
13. The check that a file can be loaded covers mistakes that Python or JavaScript report before running it. An import of a name that does not exist is not one of them. When nothing says whether a `.js` file is a module, only code that both kinds refuse is refused.

**In what was not tested**

14. **GitHub mode was never used against the real GitHub,** only against our imitation. Keep it off until a person has done the live test in section 12 of `ARCHITECTURE.md`.
15. **Only Windows was tested.** On Linux and macOS, a test process can probably outlive its time limit by starting its own session.
16. We did not prove that Windows really sends sign-in data to an outside computer in `ser-1` and `re2-6`. We treated it as real.
17. No attack was made on: name-server tricks against the downloader, starting processes through Windows management tools, `.vue` and `.svelte` files, or the live model service. The memory limit of the TypeScript worker was measured with eight kinds of dense code and one mixed set, on one computer.
18. Another unknown input may still crash the Python parser. The run then ends after the second stop, but the program does stop.
19. The gate can be slow on extreme input: about 12 seconds for a hostile 350 KB file, and 9 to 18 seconds near the 1 MB limit. The rule for model edits adds 3 to 10 seconds near that limit.
20. A folder that is swapped and swapped back between our two checks is not noticed.
21. We did not check that our pinned packages and GitHub Actions match their original projects.

**In operation**

22. If the program is killed right after it creates a branch on GitHub, there is no record until the next run for that change. `run --sync` does not look for a branch without a pull request.
23. After the GitHub app gets a new key, we can no longer confirm our older pull requests. They are shown as blocked.
24. If the program crashes or is killed twice during the same stage, the run ends and you must start a new one, also when nothing was wrong with the files. A normal stop, such as Ctrl+C, does not count.
25. If a person changes the base branch of our open pull request on GitHub, we do not notice.
26. Branches of finished pull requests stay until a person deletes them. With 100 or more branches whose names start with `sma`, delivery stops and says so.

**In what a file proves about itself**

27. **The identity check stops a mix-up, not a forgery.** A wheel, npm package or API description says its own name and version, and whoever makes a file can write anything there. We do not check who published it. That needs the checksums of the package registries and is planned with the watcher. Until then, get files for `--old` and `--new` from the provider yourself.
28. GitHub's API descriptions do not state their version, so only files whose SHA-256 is in our catalog are accepted. That says the file is the one we listed, and no more.
29. Of the servers in an API description, only the list at the top of the file is checked. An address set for a single path or operation is not.
30. We compared our reading of packages with npm 11 and pip 26 on Windows only. Another installer, such as uv, pnpm or yarn, may read a package made for that purpose differently. One example we accept is a wheel with a second zip file in front of it. We read pip's rules for placing files in its source and did not run `pip install`. For YAML we compared about 42,000 random files that we accept with the reader `yaml` for npm: none gave it another title, version or server, but in 57 it missed the title or version, or read it under another name.
31. A real package that is built in an unusual way can be refused. We tried 78 npm packages and 50 wheels from the public registries, and all but one were accepted. The npm registry corrected some very old version numbers in its list and not in the package. `express` 1.0.0-rc4 says `1.0.0rc4` in its own `package.json`, so it is refused under the listed version.
32. Runs from before this check are listed but cannot be opened, also finished ones. Their data is kept. If such a run wrote a patch, it is still in `runs/<run>/` in the data folder.
33. A fingerprint covers the two files through the release ID, which is 64 bits long. Somebody who makes both files could search for two pairs with the same ID, which takes about four billion tries. We did not try it. A change that our own comparison found also carries the full SHA-256 of a file. A change that comes only from a reviewed list, as every TypeScript change does, has no such second lock.

## What must exist before more is allowed

| Before | These must exist and be tested |
|---|---|
| **Sending to a real GitHub repository** | The live test on a private throwaway repository: signed commits, a blocked merge, a blocked workflow edit, and whether a draft pull request reaches CI secrets |
| **Running a customer's tests** | A real sandbox, such as a small virtual machine per job: no network, no secrets, hard limits, destroyed after use. It must pass its own attack test. The current runner must never be used for outside code |
| **Hosting it** | All of the following |
| Login | Accounts, sessions, and rights checked on every request. The current rule "only this computer" disappears when it is hosted |
| Webhooks | GitHub's signature checked on the raw message, and old messages refused |
| Tenants | Every customer's data, jobs, limits and model prompts kept apart, with a test for every route |
| Key vault | The GitHub app key in a service that signs without giving the key out, with a practised key change |
| Separate zones | The parts that read untrusted text on other machines than the parts that hold keys |
| Data rules | Encryption, a retention period, deletion on request, and a clear notice about what goes to the model provider |
| Watching | Alerts, backups, and a plan for an incident |
| An outside audit | By people who did not build it |

## Report a problem

**Contact: [TO BE FILLED IN BY THE OWNER BEFORE ANY RELEASE].** There is no working address yet.

Please report privately and do not open a public issue. Say which version you used, what you did, what happened and what you expected. Use fake secrets in your example. Do not test on repositories or accounts that are not yours.
