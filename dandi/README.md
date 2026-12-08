# Uploading converted sessions to the DANDI Archive

`upload_to_dandi.py` uploads the NWB files of a folder, and the behavior videos they link to, to a
Dandiset on the [DANDI Archive](https://dandiarchive.org). The data of this experiment are in
[Dandiset 001973](https://dandiarchive.org/dandiset/001973), which is embargoed: only its owners
can see it until it is released.

## Before the first upload

1. Create a DANDI account. You log in with GitHub and the account is approved by the DANDI team,
   usually within a day:
   [Creating a DANDI Account](https://docs.dandiarchive.org/getting-started/creating-account/).
2. Ask an owner of the Dandiset to add you as an owner. Without that you cannot see or upload to
   an embargoed Dandiset.
3. Copy your API key. Log in at https://dandiarchive.org and click your user initials in the top
   right corner.
4. Store the key in the `DANDI_API_KEY` environment variable of the terminal you run the upload
   from. The key gives write access to your Dandisets, so keep it out of any file in this
   repository.

   macOS and Linux:

   ```bash
   export DANDI_API_KEY=<your key>
   ```

   Windows PowerShell:

   ```powershell
   $env:DANDI_API_KEY = "<your key>"
   ```

## Uploading

Convert the sessions first (see the [README](../README.md)), with `stub_test` off. The upload
takes every `.nwb` file directly inside the folder you give it, so the `nwb_stub` sub-folder is
left out.

Check the whole procedure without uploading anything:

```bash
uv run python dandi/upload_to_dandi.py <output_dir_path> 001973 --archive production --validate_only
```

Then upload:

```bash
uv run python dandi/upload_to_dandi.py <output_dir_path> 001973 --archive production
```

`--archive` has no default, so that the destination is always a deliberate choice.

The script stops at the first step that fails, and nothing is uploaded unless every step before
the upload passed:

| Step | What it does |
|---|---|
| 1. NWB Inspector | Checks each file with the DANDI configuration. A message of importance `CRITICAL` or higher stops the upload. The three best-practice suggestions described in the [README](../README.md#checking-the-output) are expected |
| 2. Download `dandiset.yaml` | Creates `dandiset_upload/001973/` next to the folder with the NWB files, holding the metadata file of the Dandiset. A folder left there by an earlier run is deleted first |
| 3. Organize | Copies each NWB file and its video into that folder under the names DANDI requires, and rewrites the video path stored in the copy. The original files are not changed |
| 4. Validate | Runs the same validation the archive applies |
| 5. Upload | Uploads the organized folder. A file that is already in the Dandiset is uploaded again only if the local copy is newer |
| 6. Status | Prints what the archive reports for the Dandiset, including errors in its metadata (title, contributors, license and so on) |

Steps 2 to 5 run the `dandi` command line tool, and the script prints each command before running
it.

Step 3 needs the video where the NWB file says it is. The NWB file stores the location of
`mov_{session_id}.mp4` as a path relative to itself, so upload from the computer and folders the
conversion ran on, or keep the NWB files and the videos in the same relative position.

A session is stored in the Dandiset as:

    sub-{subject_id}/sub-{subject_id}_ses-{session_id}_image.nwb
    sub-{subject_id}/sub-{subject_id}_ses-{session_id}_image/{id}_external_file_0.mp4

The organized copy doubles the disk space of the sessions being uploaded, videos included. Delete
`dandiset_upload/` when the upload has finished.

## Running the steps by hand

The script is a wrapper around four `dandi` commands. You can run them yourself in a terminal
instead, from the repository root, with `DANDI_API_KEY` set. They are steps 2 to 5 of the table
above; run NWB Inspector first, as described in the [README](../README.md#checking-the-output).

```bash
# 2. Create a local folder for the Dandiset that holds only its dandiset.yaml
uv run dandi download --download dandiset.yaml --output-dir <upload_dir_path> https://dandiarchive.org/dandiset/001973/draft

# 3. Copy the NWB files and their videos into it under the names DANDI requires
uv run dandi organize --dandiset-path <upload_dir_path>/001973 --files-mode copy --update-external-file-paths --media-files-mode copy <output_dir_path>/*.nwb

# 4. Validate
uv run dandi validate <upload_dir_path>/001973

# 5. Upload
uv run dandi upload --dandi-instance dandi <upload_dir_path>/001973
```

`<upload_dir_path>` is any empty folder outside the repository. Do not leave out
`--update-external-file-paths` and `--media-files-mode copy`: without them the videos are not
uploaded. For the sandbox, use `https://sandbox.dandiarchive.org/dandiset/<sandbox_dandiset_id>/draft`
in step 2 and `--dandi-instance dandi-sandbox` in step 5, with the key in `DANDI_SANDBOX_API_KEY`.

## Adding or replacing sessions

Run the same command again. To upload only some sessions, put their NWB files in a folder of their
own and give that folder to the script.

A re-converted session replaces the NWB file of the same subject and session. Its video is
uploaded again under a new name, because the name contains an ID that changes with every
conversion. Delete the old video from the Dandiset afterwards, on the DANDI website or with
`dandi delete`.

## Trying it on the sandbox

https://sandbox.dandiarchive.org is a separate copy of the archive for testing. It has its own
login and its own API key, and Dandiset 001973 does not exist there. To rehearse an upload, log
in to the sandbox, create a new Dandiset there, store the sandbox key in `DANDI_SANDBOX_API_KEY`,
and run:

```bash
uv run python dandi/upload_to_dandi.py <output_dir_path> <sandbox_dandiset_id> --archive sandbox
```

The sandbox is for testing only and is not a place to keep or share data.

## Editing the Dandiset metadata and releasing the embargo

The title, description, contributors, funding and related publications of the Dandiset are edited
on its page on the DANDI website, not in this repository. Step 6 of the script
lists what is still missing.

Releasing the embargo and publishing a version are also done on the website; see
[Publishing Dandisets](https://docs.dandiarchive.org/user-guide-sharing/publishing-dandisets/).

## What was and was not tested

The files that are in Dandiset 001973 were uploaded on 2026-11-13 by running by hand the same four
`dandi` commands the script runs in steps 2 to 5, with the same options; they are listed in
[Running the steps by hand](#running-the-steps-by-hand).

The script itself was run through steps 1 to 4 on sessions 119247 and 124770 with
`--validate_only`. Its upload step has not been run. Use `--validate_only` first, and consider a
sandbox rehearsal before the first real upload.
