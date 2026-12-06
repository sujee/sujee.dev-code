# sujee.dev-code

Code and examples that go with posts on [sujee.dev](https://sujee.dev/).

Examples are grouped by topic. Each one lives in its own folder, has a README explaining how to run it, and links back to its blog post.

## Examples

| Topic | Example | Blog post |
|-------|---------|-----------|
| backup | [btrfs-rsync-btrbk](backup/btrfs-rsync-btrbk/): versioned backups with rsync, btrfs snapshots and btrbk retention (rsnapshot replacement) | TODO: link |
| monitoring | [iotree](monitoring/iotree/): live hierarchical disk I/O in the terminal, with per-device graphs and free space | TODO: link |

## Conventions

- **Self-contained:** each example folder stands on its own, with no dependencies on other folders.
- **Python:** each Python example is its own [uv](https://docs.astral.sh/uv/) project (`uv sync`, then `uv run ...`).
- **Stable links:** blog posts link to a tagged version of the repo, so later changes don't break older posts.

## Author

Created by [Sujee Maniyam](https://sujee.dev/)
