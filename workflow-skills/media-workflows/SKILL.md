---
name: media-workflows
description: Select workspace photos and turn them into narrated slideshows. Use for random versus visual picks, timing narration, importing Remotion assets, or checking an exported transition.
---

Use the tools advertised in this chat. A recipe is not a reason to enable a permission.

- "Pick three random photos": use `sample_images(path,count)`, then read the returned paths. "Pick three that tell a story": prepare the folder with managed handling and `process_all=false`, inspect its labelled contact sheets, then examine the shortlisted originals. Neither task needs a Python copy of a dataset.
- For a narrated edit, generate the spoken lines first. Time each shot to its actual audio duration. For motion, import the named assets into the Remotion project's public folder with `import_remotion_assets`; use the returned names with `staticFile()`. The basic FFmpeg slideshow makes hard cuts.
- Verify the exported MP4, not just the composition source. Probe dimensions, duration and audio; use `inspect_video_frames` with transition start and duration in seconds. Check the intended subject across frames. One sudden change is not a fade. Report what was rendered and what remains unverified.
