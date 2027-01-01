# PixelTrace method guide

## Entry points

| Need | Command | Settings |
| --- | --- | --- |
| Compare incoming photos once | `pixeltrace match --source /path/to/incoming` | `media` is the existing archive |
| Compare one remote photo | `pixeltrace match --source 'https://example.com/photo.jpg'` | Use a direct image URL |
| Check the setup | `pixeltrace doctor` | Says what to fix, and how |
| Watch an archive continuously and open the dashboard | `pixeltrace watch` | `media`, `db`, `checkpoint`, and `port` |

The commands above use `pixeltrace.yaml`, or else the demo in `demo.yaml`. Paths in YAML resolve relative to
that file. Select a separate configuration with `--config`.

## Important methods

| Method | Responsibility |
| --- | --- |
| [`match_source`](../pixeltrace/intake/matcher.py) | Loads incoming photos, reuses current archive records where available, and returns the comparison report. |
| [`read_photo` and `stage_url`](../pixeltrace/intake/sources.py) | Read image metadata and checksums. URL downloads use the YAML size and timeout settings and are kept in temporary storage. |
| [`archive_records`](../pixeltrace/storage/intake.py) | Reads existing file metadata and attaches group membership when the catalog has grouped its current inventory. Matching opens the catalog read-only. |
| [`Matcher.match`](../pixeltrace/intake/matcher.py) | Checks exact hashes first. On a large archive, it selects visual candidates using perceptual hashes and optional DINOv2 embeddings. |
| [`verify`](../pixeltrace/agents/grouping/matching.py) | Checks global and local pixel agreement for resizes, verifies crop geometry, and uses exact JPEG reproduction to confirm recompression or recover a closely aligned crop. |
| [`read_config`](../pixeltrace/configuration/settings.py) | Merges packaged defaults with project YAML, validates settings, and resolves paths. |
| [`Watcher.run`](../pixeltrace/workflow/service.py) | Watches for file events, coalesces nearby changes, and invokes the graph for the current archive revision. |
| [`GraphRunner.run`](../pixeltrace/workflow/graph.py) | Runs the archive and visual-analysis branches in parallel after scanning, then joins them for SEO. SQLite checkpoints preserve completed work. |
| [`MatchJob.start` and `progress`](../pixeltrace/workflow/match_job.py) | Run intake matching in a background thread and publish counts for the dashboard. |
| [`update_group`](../pixeltrace/web/duplicates.py) | Validate a grouping edit and store choices for the current file revisions. |
| [`apply_overrides`](../pixeltrace/agents/grouping/overrides.py) | Apply valid reviewer choices after automatic duplicate detection. |
| [`backup_and_reset`](../pixeltrace/storage/reset.py) | Save and verify a SQLite backup before replacing the catalog with an empty one. |
| [`describe`](../pixeltrace/agents/description/worker.py) | Generate and persist a Qwen description for each distinct image. |
| [`photo_context`](../pixeltrace/agents/seo/context.py) | Assemble available file, website, source and place context for SEO. |
| [`inspect_photo`](../pixeltrace/agents/description/conditions.py) | Use Qwen to return structured visual estimates of light, broad time of day, season, and visible clues. |
| [`refine` and `SeoMetadata`](../pixeltrace/agents/seo/worker.py) | Generate and validate the four JSON fields with the configured local text model. |
| [`scene_notes`](../pixeltrace/storage/labelling.py) | Read Qwen's scene description from the stored tool trace for photo details. |
| [`approved_ids` and `group_data`](../pixeltrace/storage/library.py) | List current approvals and read file metadata and source usages. |
| [`apply_review`](../pixeltrace/web/review.py) | Validates human review actions and saves decisions through the storage package. |

## Interpreting comparison results

- `matched` means an exact byte match or one existing group supported by
  visual checks. The matches list includes the relation and method.
- `needs_review` means alignment was inconclusive or multiple candidates
  passed the visual check.
- `no_match_found` means no examined candidate passed. On large archives the
  visual search uses a bounded shortlist.
- `error` means a source image could not be read or a file changed mid-scan.

Matching leaves the input images, catalog, and review decisions intact.


## Dashboard transport

The watcher pushes JSON updates over Server-Sent Events. The [live architecture
guide](architecture.md) covers the stream, browser reconnection, and how the
background watcher runs independently.
