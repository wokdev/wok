# Getting Started with Git Wok

## Introduction

**Git Wok** seamlessly manages multiple Git repositories simultaneously. Its core methodology resembles popular package managers such as `cargo`, `poetry`, or `npm`.

The `wok.toml` configuration file is the heart of your workspace, similar to how `Cargo.toml` is central to Rust projects or `package.json` to Node.js projects.

Submodule objects, once committed to the umbrella repository, serve as a lock file—capturing the exact state of each repository at a specific commit.

## Installation

Git and, for repositories that use it, Git LFS must be installed. Wok calls the `git` and `git lfs` commands, so hooks and credentials are the ones Git already uses.

### With uv or pipx

```sh
uv tool install wok
```

```sh
pipx install wok
```

### With Homebrew (macOS/Linux)

```sh
brew tap wok/wok https://codeberg.org/wok/homebrew-wok
brew trust wok/wok
brew install wok
```

### From source

```sh
git clone https://codeberg.org/wok/wok
cd wok
uv sync
uv tool install --editable .
```

The crates.io package `git-wok` is discontinued. Uninstall it with `cargo uninstall git-wok` if it is still on your `PATH`.

### What changed in Wok 2.0

Wok 2.0 is a rewrite in Python. It is published on PyPI as `wok` and replaces the Rust `git-wok` crate. The `wok.toml` format is unchanged, and so are the commands.

- **Git does the work.** Wok runs the `git` and `git lfs` commands instead of libgit2. `pre-commit` and `pre-push` hooks run, and your credentials and Git configuration apply.
- **Repositories run in parallel.** On a terminal each repository gets a live section that shows Git's own output (progress, hooks, colors) and collapses into one summary line when it finishes. Use `-j1` when a command needs to prompt you.
- **Failures set the exit status.** A command exits with `1` when any repository fails. See [Exit Status](cli.md#exit-status).

## Agent Skills

AI agents working in a wok-managed workspace can install the [wok agent skills](https://codeberg.org/wok/skills) to operate multirepos correctly using the `wok` CLI:

```sh
npx skills add https://codeberg.org/wok/skills.git
```

Supports Cursor, Claude Code, Codex, Gemini CLI, OpenCode, and [65+ more agents](https://agentskills.io).

## Creating a Workspace

Git Wok offers two approaches to create a workspace:

### Option 1: Initialize in an Existing Git Repository

Use this when you already have a git repository with submodules:

```sh
cd my-project-space
wok init
```

This will:
- Create a `wok.toml` configuration file
- Introspect existing submodules and add them to the config
- Optionally switch submodules to match your current branch

### Option 2: Assemble a New Workspace

Use this to convert a directory with multiple git repositories into a workspace:

```sh
# Create workspace directory with component repos
mkdir my-workspace
cd my-workspace

# Create or clone component repositories
git clone https://github.com/user/api.git
git clone https://github.com/user/frontend.git
git clone https://github.com/user/docs.git

# Assemble them into a workspace
wok assemble .
```

The `assemble` command will:
- Initialize the umbrella repository if needed
- Register each subdirectory as a git submodule
- Create the `wok.toml` configuration file
- Preserve remote URLs from component repositories

## Basic Workflow

### Check Status

View the status of all repositories in your workspace:

```sh
wok status
```

Example output:
```
🔒 umbrella [main]: needs locking
✅ api [main]: clean
⬆ frontend [develop]: new commits
❌ docs [main]: has uncommitted changes
```

### Add a Repository

Add an existing submodule to your workspace configuration:

```sh
git submodule add https://github.com/user/new-component.git component
wok add component
```

### Switch Branches

Switch all repositories to match the umbrella's branch:

```sh
git checkout feature-x
wok switch --all
```

Or switch with more control:

```sh
# Switch specific repos
wok switch api frontend

# Switch all repos
wok switch --all

# Switch to a different branch
wok switch --all --branch develop

# Create branch if it doesn't exist
wok switch --all -c --branch feature-y
```

### Update Repositories

Fetch and merge the latest changes from remotes:

```sh
wok update
```

This will:
- Fetch changes from remote for each repository
- Merge changes into the configured branch
- Commit updated submodule state to the umbrella repo
- Fetch and merge the umbrella repository itself (use `--no-umbrella` to skip)

Use `--no-commit` to stage changes without committing:

```sh
wok update --no-commit
```

### Lock Submodule State

Commit the current submodule commit references:

```sh
wok lock
```

This ensures the umbrella repository captures the exact commit hashes of all submodules.

### Push Changes

Push changes from all repositories:

```sh
# Push repos matching current branch
wok push

# Push all configured repos
wok push --all

# Set upstream for new branches
wok push --all -u
```

### Tag Releases

Create and manage tags across repositories:

```sh
# List tags in all repos on current branch
wok tag

# Create tag in all repos
wok tag --all create v1.0.0

# Create signed tag and push
wok tag --all create v1.0.0 --sign
wok tag --all push

# Tag only repos with new changes (no tags on HEAD)
wok tag --all create v1.2.0 --updated

# Tag specific repos
wok tag create v1.0.0 api frontend
```

## Advanced Features

### Selective Repository Targeting

Most commands support three targeting modes:

1. **Branch-based (default)**: Operate on repos matching the umbrella's current branch
2. **All repos**: Use `--all` flag to operate on all configured repos
3. **Specific repos**: List repo paths explicitly

Examples:
```sh
# Only repos on 'main' branch
git checkout main
wok push

# All configured repos
wok push --all

# Specific repos only
wok push api docs
```

### Skip Lists

Exclude repositories from bulk operations while retaining the ability to target them explicitly:

Edit `wok.toml`:
```toml
[[repo]]
path = "archived-component"
head = "main"
skip_for = ["push", "update", "tag"]
```

Now `wok push --all` will skip `archived-component`, but `wok push archived-component` will still work.

### Shell Completion

Generate shell completion scripts:

```sh
# Bash
wok completion bash > ~/.local/share/bash-completion/completions/wok

# Zsh
wok completion zsh > ~/.zsh/completions/_wok

# Fish
wok completion fish > ~/.config/fish/completions/wok.fish
```

## Configuration File

The workspace configuration lives in `wok.toml` at the root of your umbrella repository. See the [Wokfile documentation](wokfile.md) for detailed syntax.

## Common Workflows

### Feature Development Workflow

```sh
# Start feature branch
git checkout -b feature-new-api
wok switch --all -c --branch feature-new-api

# Make changes in subrepositories...
# (work in api/, frontend/, etc.)

# Check status
wok status

# Lock state periodically
wok lock

# Push changes
wok push --all -u

# Merge and tag release
git checkout main
git merge feature-new-api
wok tag --all create v2.0.0 --sign
wok tag --all push
```

### Maintenance Workflow

```sh
# Update all repos to latest
wok update

# Review changes
wok status

# If satisfied, the umbrella repo now has a commit with updated submodules
git push
```

### Adding a New Repository

```sh
# Add as submodule first
git submodule add https://github.com/user/new-repo.git new-repo

# Register with wok
wok add new-repo

# Initialize and switch to current branch
wok switch -c new-repo

# Commit configuration
git add wok.toml .gitmodules new-repo
git commit -m "Add new-repo to workspace"
```

## Troubleshooting

### "Git Wok file not found"

Ensure you're in the umbrella repository root, or use `-f` to specify the path:

```sh
wok -f path/to/wok.toml status
```

### "Branch does not exist"

Use `--create` when switching to a new branch:

```sh
wok switch --all -c --branch new-feature
```

### Merge Conflicts During Update

The `update` command will report conflicts. Resolve them manually in each affected repository, then commit:

```sh
cd affected-repo
# Resolve conflicts
git add .
git commit

cd ..
wok lock  # Update umbrella with resolved state
```

### Authentication Failures During Update/Push

If `wok update` or `wok push` fail with authentication errors, check the same Git configuration you use for `git fetch`. Wok uses your git configuration.

**Diagnostic Steps:**

1. **Test authentication explicitly:**
   ```sh
   wok test-auth
   ```
   This will attempt to connect to your remote and show detailed debugging information.

2. **Check SSH agent availability:**
   ```sh
   echo $SSH_AUTH_SOCK
   ssh-add -l
   ```
   If the SSH agent is not running, start it:
   ```sh
   eval $(ssh-agent)
   ssh-add
   ```

3. **Verify SSH key permissions:**
   ```sh
   ls -la ~/.ssh/
   chmod 600 ~/.ssh/id_*
   chmod 644 ~/.ssh/id_*.pub
   ```

4. **Test SSH connection directly:**
   ```sh
   ssh -T git@github.com  # or your git host
   ```

5. **Check credential helper configuration:**
   ```sh
   git config --global credential.helper
   ```
   If not set, you can configure it:
   ```sh
   git config --global credential.helper cache
   ```

**Common Fixes:**

- **SSH agent not accessible:** Ensure `SSH_AUTH_SOCK` is set and the socket file exists. Wok runs the `git` command, which uses that agent.
- **SSH keys with passphrase:** Ensure keys are added to the SSH agent with `ssh-add`.
- **Wrong key permissions:** SSH keys should be readable only by you (`chmod 600`).
- **Credential helper:** Configure the helper with `git config`. Wok uses that same helper.

### Git LFS Not Installed

If `wok update` or `wok push` detects a repository that uses Git LFS, it will run Git LFS transfer commands. If `git-lfs` is missing, install it first:

```sh
sudo dnf install git-lfs
git lfs install
```

After installation, rerun the `wok` command.

### Git configuration

Wok uses your git configuration. SSH keys, credential helpers, `insteadOf` rewrites, and hooks are the ones the `git` command already uses. `wok test-auth -v` prints Git's own trace while it contacts the remote.

### Submodule Not Initialized

Initialize submodules if needed:

```sh
git submodule update --init --recursive
```

## Next Steps

- Read the [CLI Reference](cli.md) for detailed command documentation
- Learn about [Wokfile syntax](wokfile.md) for advanced configuration
- Join the community on [Delta Chat](https://i.delta.chat/#667BD2FB6B122F4138F29A17861B4E257DCDFDB9&a=lig%40countzero.co&g=Git%20Wok&x=0FgEK_cMRZ6NMvG1PAekdJE3&i=9Jn9KZM9tErF-O0k8xvadsn_&s=DyV77Vq3p4y86HX9rRuOMvm2)
