# Setting Up Google Drive Sync (`rclone`)

RetroCam never handles or stores your Google password or OAuth client tokens inside the repository. You authorize `rclone` directly on the Pi once:

## 1. Run Interactive `rclone config` on the Pi

```bash
ssh abhiroop@192.168.1.12
rclone config
```

1. Choose `n` (**New remote**), name it **`gdrive`** (matching `sync.remote_name: "gdrive"` in `config/app.yaml`).
2. Choose **`drive`** (**Google Drive**).
3. Leave `client_id` and `client_secret` blank (or use your own if desired), scope **`1`** (Full access, or **`2`** drive.file), leave `root_folder_id` blank, `Use web browser to automatically authenticate rclone with remote?` -> `n` if headless over SSH, then follow `rclone authorize "drive"` on your Windows PC and paste the token back into the Pi terminal.
4. Keep `Configure this as a Shared Drive?` -> `n`, confirm `y`, then quit `q`.

## 2. Verify Upload Path

```bash
rclone lsd gdrive:
```

Once verified, enable **Google Drive Sync** inside RetroCam **Settings** (or set `sync.enabled: true` in `config/app.yaml`). Photos upload automatically into `gdrive:RetroCam/YYYY-MM-DD/` with `--bwlimit=512k`, size/MD5 verification, and persistent SQLite WAL retries across offline gaps and power cycles.
