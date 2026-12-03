# ProEdit Studio — User Guide

ProEdit Studio is a desktop video editor with local AI captions. Everything runs on your
own PC: no account, no subscription, no uploads.

---

## 1. First launch

1. Double-click **PROEDIT_STUDIO.exe**. Nothing needs installing.
2. ProEdit detects your hardware and shows the **Hardware & Performance** window. It lists:
   - your GPU, VRAM, RAM and CPU threads;
   - whether NVENC (GPU export) and NVDEC/CUDA (GPU decoding) work;
   - the settings it chose for you: frame-cache size, preview resolution and whether proxies are recommended.
3. Open **AI → Model Manager…** (also in the Help menu) and download the AI pieces you want. See section 9.

Your data lives in `%APPDATA%\ProEditStudio`:

| Folder | Contents |
|---|---|
| `models` | AI models and the CUDA pack |
| `cache` | audio cache, waveforms, thumbnails |
| `proxies` | low-resolution editing copies |
| `autosave` | autosaves and backups |
| `logs` | `proedit.log`, which is useful for bug reports |

To run hardware detection again, use **Help → Hardware & Performance… → Re-detect hardware**, or start the exe with `--redetect`.

---

## 2. Easy Mode and Pro Mode

The buttons are at the top right; **Ctrl+Tab** toggles between them.

- **Easy Mode** hides advanced controls and shows one-click **Looks** in the Properties panel.
  It keeps the essentials: import, cut, captions and export.
- **Pro Mode** shows everything: keyframes, every effect parameter, blend modes, the audio
  effect chains, the ripple and roll tools, and multicam.

Both modes edit the same project, so you can switch at any time.

---

## 3. Workspace

| Panel | Purpose |
|---|---|
| **Media Library** | Imported files, bins (folders), thumbnails, proxies |
| **Effects** | Video effects, Looks, transitions and audio effects. Drag onto clips. |
| **Preview** | Playback, transport controls, safe-area guides, preview quality |
| **Timeline** | Caption row, video tracks (V1, V2, …), audio tracks (A1, A2, …) |
| **Properties** | Settings of the selected clip: transform, speed, effects, keyframes |
| **Captions** | Generate, edit and style captions |
| **AI Assistant** | Silence removal, scenes, highlights, reframe, stabilisation, suggestions |
| **Audio Mixer** | Track faders, mute/solo, level meters, auto-ducking, master effects |
| **Export** | Presets, codecs, the render queue |

- **Moving panels:** drag a panel's title bar to dock it anywhere, or drop it onto another panel to make tabs.
- **Detaching panels:** double-click a title bar to float the panel. This is handy on a second monitor.
- **Workspaces:** **View → Workspaces** has *Editing*, *Color*, *Audio* and *Captions* layouts.
  - **Save Current Workspace…** stores your own layout.
  - **Reset to Default** restores the original.

---

## 4. Importing media

You can import three ways:

- **Import** (Ctrl+I) for files.
- **Folder** for a whole folder. Sub-folders become bins.
- Drag files or folders from Explorer onto the Media Library or straight onto the timeline.

**Supported formats**

- **Video:** MP4, MOV, MKV, AVI, WebM, plus most other formats FFmpeg reads (M4V, MTS, FLV, …).
- **Audio:** WAV, MP3, AAC/M4A, FLAC, OGG, Opus.
- **Images:** PNG, JPG/JPEG, GIF, SVG, BMP, TIFF, WebP.

**Proxies.** For 4K/8K or long-GOP camera footage, right-click videos in the Media Library and choose **Generate proxies**.
- A 540p editing copy is made, using NVENC when it is available.
- The preview uses the proxy; **export always uses the original**.
- **Use proxies for playback** in the same menu turns proxy playback on or off.

**Missing media.** When you open a project whose files have moved, ProEdit asks for the new folder
and relinks every file it finds there by name. Missing clips show **OFFLINE** on the timeline.
You can also right-click media and choose **Relink…** or **Relink all offline media in folder…**.

**Smart Organize** (AI menu) sorts the library into bins by type, orientation and length.

---

## 5. Editing on the timeline

### Adding clips
- Drag media onto a track, or double-click media to append it to the end of the sequence.
- A video with sound puts its picture on a V track and its audio on an A track. The two parts are linked.
  **Clip → Unlink Audio/Video** separates them.
- Add more tracks with **+V** or **+A** above the track headers. There is no track limit.

### Tools
| Key | Tool | What it does |
|---|---|---|
| **V** | Select | Click to select; Ctrl/Shift-click for multiple; drag to move; drag clip edges to trim |
| **C** | Razor | Click a clip to cut it there |
| **B** | Ripple | Trimming an edge also moves every later clip, so no gap appears |
| **N** | Roll | Drag the cut between two clips to move it; total length stays the same |

**Snapping** (S) snaps to clip edges, the playhead and markers.

### Common edits
- **Split at playhead:** Ctrl+K.
- **Delete:** Delete leaves a gap; **Shift+Delete** ripple-deletes and closes it.
- **Close Gap at Playhead:** in the Sequence menu.
- **Copy, cut, paste, duplicate:** Ctrl+C, Ctrl+X, Ctrl+V (at the playhead), Ctrl+D.
- **Speed and duration:** Ctrl+R. Any speed from 5 % to 1600 %. Audio is resampled with the picture, so its pitch changes with speed.
- **Reverse clip:** Clip menu.
- **Freeze frame:** Ctrl+Shift+F. Inserts a still of the current frame.
- **Enable / Disable clip:** keeps the clip on the timeline but hides it.
- **Markers:** press M. Use ↑/↓ to jump between edit points.
- **Nest Selected Clips:** turns the selection into a single clip that holds its own sequence.
  Double-click the nested clip to open it.
- **Undo / redo:** Ctrl+Z / Ctrl+Y. The history has no practical limit.

### Titles
Press **T**, or click **Title** in the toolbar, to add a text clip. In Properties you can set:
- text, font, size and colour;
- outline, shadow and background box;
- alignment and position.

Titles can be keyframed like any other clip.

### Multicam
1. Select two or more angles in the Media Library.
2. Choose **Clip → Create Multicam from Selected Media…** (or right-click in the Media Library) and pick how to sync them:
   by audio waveform (automatic) or by the start of the clips.
3. Play the sequence and press **1–9** to cut to that angle at the playhead.

---

## 6. Properties, keyframes and transforms

Select a clip to see its settings in **Properties**.

- **Transform:**
  - position, scale, rotation and opacity;
  - crop (left/right/top/bottom) and flip H/V;
  - blend mode (Normal, Multiply, Screen, Overlay, Add, Soft Light, Difference, …).
  You can also drag the picture directly in the Preview: drag the centre to move it, drag a corner to scale it, or use Ctrl+wheel.
- **Fit:** fit, fill, stretch or none, for media that doesn't match the sequence size.
- **Keyframes.** Every animatable value has a **◇** button.
  - Click ◇ to add a keyframe at the playhead. Change the value at another time and a new keyframe is added automatically.
  - Use **◀ ▶** to jump between keyframes.
  - Keyframes appear as small diamonds on the clip in the timeline.
  - **Right-click ◇** to choose the easing from that keyframe to the next: Linear, Ease In, Ease Out,
    Ease In & Out, or Hold (jump).
- **Zoom / Ken Burns:** keyframe scale and position.
- **Custom aspect ratio:** **Sequence → Sequence Settings…** offers presets (16:9, 9:16, 1:1, 4:5, 21:9) or any resolution and frame rate.

---

## 7. Effects, colour and transitions

Drag an effect from the **Effects** panel onto a clip, or select a clip and double-click the effect.
Effects stack from top to bottom. You can reorder them, switch any off, or delete them in Properties,
and most parameters can be keyframed.

| Category | Effects |
|---|---|
| Blur & Sharpen | Gaussian Blur, Directional/Motion Blur, Radial Zoom Blur, Sharpen |
| Stylize | Glow, Film Grain, Vignette, Digital Glitch, Chromatic Aberration, Light Leak, Pixelate, Posterize, Mirror, Drop Shadow |
| Distort | Lens Distortion, Wave Warp, Twirl |
| Color | Basic Color Correction (exposure, contrast, saturation, temperature, tint, highlights, shadows), Color Wheels (lift/gamma/gain), Levels, Hue/Saturation, LUT (.cube), Black & White, Sepia, Invert, Duotone |
| Keying & Masks | Chroma Key (green/blue screen), Luma Key, Shape Mask (rectangle/ellipse, feather, invert), AI Background Removal |

- **Looks** are ready-made effect combinations: Cinematic, Vintage Film, Vivid, Black & White,
  Dreamy Glow, Cyberpunk, Glitch, Warm Sunset and Cool Teal. To create your own, build an effect
  stack and click **Save effect stack as preset…** in Properties.
- **Chroma key.**
  1. Add **Chroma Key**.
  2. Click **Auto key colour**, which samples the background.
  3. Adjust tolerance, softness and spill.
  4. Put the background clip on a lower track.
- **LUTs:** add the **LUT** effect, then load any `.cube` file. LUTs are copied into the app's `luts` folder.
- **Transitions:**
  - Drag a transition onto the start of a clip.
  - The transition blends from the clip before it on the same track. If there is no clip before it, it blends from black.
  - Set the duration in Properties.
  - Available transitions: Cross Dissolve, Dip to Black/White, Wipes (4 directions), Slide, Push, Zoom, Circle Reveal, Blur Dissolve and Flash.
- **Stabilization:** **Clip → Stabilize** analyses camera shake and smooths it. Raise the smoothing value for a steadier shot.
- **Motion tracking:**
  1. Choose **Clip → Add Mask & Track Motion**.
  2. A Shape Mask is added. Place it over the object (Center X/Y, Width/Height in Properties).
  3. Put the playhead on the first frame and click **Track mask (motion tracking)…**. The mask follows the object.
  4. **AI → Track Object → Attach Overlay** makes another clip (a title, a sticker) follow the tracked object.

---

## 8. Audio

- **Waveforms** are drawn on audio clips.
- **Volume:** the **Volume** and **Pan** sliders in Properties. Keyframe them (◇) for automation.
  **Fade in s / Fade out s** add fades, which are drawn on the clip.
- **Audio Mixer:**
  - a fader, mute (M), solo (S) and a level meter per track;
  - a **role** per track (dialogue or music);
  - an **FX** button per track for its effect chain;
  - **Master** fader and master effects.
- **Auto-ducking:**
  1. Set the music track's role to *music* and the voice track's role to *dialogue*.
  2. Tick **Auto-ducking** and set the amount and threshold. Music then drops automatically whenever someone speaks.
- **Audio effects:** EQ (low/mid/high and filters), Compressor, Limiter, Noise Gate, Noise Reduction,
  Voice Enhance, Voice Isolation and Gain.
- **Normalize Audio** (Clip menu) sets loudness to a target level.
- **Sync Clips by Audio** (AI menu) lines up a separately recorded microphone track with the camera audio.

---

## 9. AI Model Manager

Open it with **AI → Model Manager…** or **Help → Model Manager…**. AI models are **not** inside the exe, because they are
40 MB to 3 GB each. They download once and then work offline.

| Model | Size | Use |
|---|---|---|
| Whisper Tiny / Base | 75 / 145 MB | Fast draft captions |
| **Whisper Small** | 485 MB | Good default |
| Whisper Medium | 1.5 GB | High accuracy |
| **Whisper Large v3 Turbo** | 1.6 GB | Recommended with an RTX GPU: near-best accuracy, fast |
| Whisper Large v3 | 3.1 GB | Best accuracy |
| **NVIDIA CUDA pack** | ~1.6 GB | Runs captions and background removal on the GPU |
| U2-Net Portable / Human Seg | 5 / 168 MB | AI background removal |

**For an RTX card, install the CUDA pack plus Whisper Large v3 Turbo.** Restart ProEdit after
installing the CUDA pack. Without the CUDA pack, everything still works on the CPU, only slower.

- **Offline install:** on another PC, download a CTranslate2 Whisper folder (for example
  `Systran/faster-whisper-small` from Hugging Face), copy it over, and choose **Install from folder/file (offline)…**.
- **Delete** frees the disk space again.

---

## 10. AI captions

1. Open the **Captions** panel (Captions → Generate Captions…).
2. Choose the following settings:
   - **Model**: any installed Whisper model.
   - **Language**: *Auto-detect*, or pick from about 100 languages.
   - **Translate to English**: optional.
   - **Speaker labels**: *Off*, *Auto* or *2–6*. This labels who is speaking.
   - **Range**: whole timeline, or the In/Out range only.
   - **Template**: the caption style to start with.
3. Click **Generate**. The whole timeline mix is transcribed with word-level timings and punctuation.
   Captions appear on the **CC Captions** row at the top of the timeline.
4. **Edit captions:**
   - The list in the Captions panel shows Start, End, Speaker and Text. Double-click a cell to edit it.
     Click a row to jump there. Double-click a caption block on the timeline to open the list.
   - On the timeline, drag a caption block's **edge** to retime it, or drag its **middle** to move it.
     Word timings follow, and captions never overlap.
   - Buttons: **＋** (add at playhead), **－** (delete), **Merge**, **Split** (at playhead), **Punctuate**.
5. **Style captions:**
   - **Presets:** Clean, Bold Pop, Karaoke (word-by-word highlight), Boxed Subtitles, Single Word Punch,
     Neon Glow, Typewriter, Bounce Creator, Minimal Lower Third.
   - **Settings:** font, size, bold/italic/UPPERCASE, colours, highlight colour, outline, shadow, background box and opacity,
     position, words per caption, max lines, animation (none/pop/fade/bounce/karaoke/typewriter),
     highlight the spoken word, word-by-word.
   - **Save style as template…** keeps your own creator template. It appears in every template list.
     **Delete my template** removes it.
6. **Export captions:**
   - **Captions → Export SRT / VTT…**
   - Burn the captions into the video with the export option **Burn in captions**. This is on by default.
   - Or tick **Also save captions as .srt** to write a sidecar file next to the video.
   - Tick **Include speakers** to put speaker names in exported SRT/VTT.
   - **Import SRT/VTT** brings in existing subtitles.

**Speaker detection** groups voices by their sound, so it is approximate. Rename or fix speakers in the Speaker column.

---

## 11. AI Assistant

| Feature | What it does |
|---|---|
| **Remove Silences / Long Pauses** | Finds quiet parts (threshold set automatically or by you). Mark only, or cut and close the gaps. Captions shift to match. |
| **Detect Scenes & Split** | Cuts a clip at every shot change |
| **Find Highlights** | Marks the most energetic moments (audio peaks and motion) |
| **Auto Reframe for Vertical** | Makes a 9:16 copy of the sequence, with the frame following faces and motion |
| **Noise Reduction / Voice Enhancement / Voice Isolation** | Adds the matching audio effect to the selected clips |
| **AI Background Removal** | Cuts out people without a green screen. Needs a U2-Net model. |
| **Stabilize Clip** | Removes camera shake |
| **Smart Organize Media** | Sorts the library into bins |
| **Editing Suggestions** | Checks your edit: missing captions, long pauses, clipping or quiet audio, long uncut clips, low-resolution or wrong-orientation media, no transitions, Shorts length. Double-click a suggestion to run its fix. |

---

## 12. Exporting

Open the **Export** panel with Ctrl+E.

1. Choose a **preset**: YouTube 1080p, 1440p or 4K; YouTube Shorts; TikTok; Instagram Reels; Twitch;
   High Quality 1080p or 4K; 720p; 8K HEVC; ProRes 422 HQ; WebM VP9; MKV AV1; or AVI.
2. Adjust the settings if you need to:
   - **Container:** MP4, MOV, MKV, AVI or WebM.
   - **Video codec:** H.264, HEVC, AV1, VP9, ProRes or MPEG-4.
   - **Resolution and frame rate:** 720p, 1080p, 1440p, 4K, 8K, or custom.
   - **Rate control:** constant quality (CRF/CQ) or target bitrate.
   - **Speed:** Fastest … Best.
   - **Audio:** codec, bitrate and sample rate.
   - **Range:** entire sequence, or the In/Out range.
   - **Options:** burn in captions, also save .srt, audio only, open folder when done.
3. Tick **Use GPU (NVENC)**. It is on automatically when the GPU passed the test at start-up.
4. Click **Export**. Jobs run in the background queue, so you can keep editing, and you can cancel them.

A few notes:
- H.264 is limited to 4096 px wide. For 8K, use HEVC or AV1.
- **File → Export Frame as PNG…** (Ctrl+Shift+E) saves the current frame.

---

## 13. Projects, autosave and recovery

- Projects are `.pep` files: plain JSON that references your media. Media is never copied.
- **Saving:** Ctrl+S saves the project. Before each save, the previous version is kept as `.pep.bak`.
- **Autosave:** every 2 minutes by default (change this in Preferences). Timestamped backups go in the `autosave` folder.
- **Crash recovery:** if ProEdit closes unexpectedly, the next start offers to restore your latest autosave.
- **Templates:** **File → New** lists the project templates (YouTube, Shorts/TikTok, Square, …) and your own.
  To make your own, use **File → Save as Template…**.
- **Multiple sequences:** **Sequence → New Sequence…** and **Switch Sequence**.

---

## 14. Performance tips

- Lower the **preview quality** in the Preview panel (Auto, Full, 1/2, 1/4) for smooth playback of heavy effects.
- Use **proxies** for 4K+ footage, or for HEVC phone footage played back on the CPU.
- Effects and compositing run on the CPU (multi-threaded). Your GPU decodes video (NVDEC), encodes the export (NVENC) and runs the AI models (CUDA).
- The status bar shows RAM, VRAM and cache use.
  - ProEdit keeps its frame cache inside the budget it detected.
  - If system RAM gets low, ProEdit empties its frame cache automatically.
  - Change the budget in **Edit → Preferences…** (Ctrl+,).

---

## 15. Keyboard shortcuts

| Keys | Action |
|---|---|
| Space | Play / pause |
| J / K / L | Reverse / stop / forward (press again for 2×, 4×) |
| ← / → | Previous / next frame |
| Shift+← / → | Back / forward 1 second |
| ↑ / ↓ | Previous / next edit point |
| Home / End | Start / end |
| I / O | Mark in / out |
| Ctrl+K | Split at playhead |
| Delete / Shift+Delete | Delete / ripple delete |
| Ctrl+Z / Ctrl+Y | Undo / redo |
| Ctrl+C / X / V / D | Copy / cut / paste / duplicate |
| V / C / B / N | Select / Razor / Ripple / Roll |
| S | Snapping |
| + / − / \\ | Zoom in / out / fit |
| M | Marker |
| T | Title |
| Ctrl+R | Speed / duration |
| Ctrl+Shift+F | Freeze frame |
| Ctrl+I / Ctrl+E | Import / Export |
| Ctrl+Shift+E | Export current frame as PNG |
| Ctrl+S / Ctrl+Shift+S | Save / Save as |
| F11 | Full-screen preview |
| 1–9 | Switch multicam angle |
| Ctrl+Tab | Easy / Pro mode |

The full list is under **Help → Keyboard Shortcuts**.

---

## 16. Troubleshooting

| Problem | Fix |
|---|---|
| Captions are slow | Install the **CUDA pack** and restart. Use Large v3 Turbo or Small. |
| "CUDA failed, using CPU" in the log | Update your NVIDIA driver (RTX 50-series needs driver 570 or newer). Reinstall the CUDA pack. Captions still work on the CPU. |
| NVENC not available | Update the NVIDIA driver. Close other apps that are encoding (OBS, for example), because consumer GPUs limit how many encodes run at once. |
| Playback stutters | Lower the preview quality, create proxies, or turn off heavy effects while editing. |
| Windows SmartScreen warning | The exe is not code-signed. Click *More info → Run anyway*. |
| Slow first start | The single-file exe unpacks itself to a temp folder on each start. Build with `build.bat onedir` for instant start-up. |
| Something crashed | Your work is autosaved. Send `%APPDATA%\ProEditStudio\logs\proedit.log` with the report. |
