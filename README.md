<p align="center"><img src="assets/logo.png" alt="Long Page Scanner logo" width="128"></p>

# Long Page Scanner

A desktop utility for scanning long sheets (such as Folio `8.5 x 13 in` and Legal `8.5 x 14 in`) on an A4 flatbed scanner (built for Epson L3210) by scanning the top and bottom halves and automatically stitching them together.

<p align="center"><img src="assets/screenshot.png" alt="Long Page Scanner — top and bottom halves merged into one long page" width="900"></p>

## Features

- **Direct Windows Scanning (WIA):** Scan directly from connected WIA scanners with configurable DPI (`150`, `200`, `300`, `600`), color mode (`Color` / `Grayscale`), or via the Windows scan dialog fallback.
- **Image Loading & Drag-and-Drop:** Load existing scans (`PNG`, `JPG`, `BMP`, `TIFF`) via **Open...** or by dragging and dropping onto the Top/Bottom preview cards.
- **Automatic Overlap Detection & Blending:** Uses OpenCV multi-band template matching (with a `cv2.Stitcher` fallback and a manual pixel-overlap option) and feathers the seam across the overlap.
- **Zoomable Preview:** Click any preview card (Top, Bottom, or Merged) to inspect the result with pan, scroll-zoom, fit, and 100% actual-size controls.
- **Export Options:** Save the merged page as `PNG`, `JPEG`, or `PDF` scaled to the selected DPI.
- **Dark & Light Themes:** Toggle between Dark and Light UI themes in the sidebar.
- **In-app Help:** The sidebar **Help** button (or `F1`) opens a dialog with the two page-placement pictures (`assets/help1.png`, `assets/help2.png`) and a short guide to using the app.

## Requirements

- Windows (for WIA direct scanning)
- Python 3.10+

Install dependencies:

```bash
pip install PyQt6 opencv-python numpy pywin32
```

## Usage

Run the application:

```bash
python main.py
```

### Workflow

1. **Scan Top:** Place the page face down with the **top** edge at the glass reference corner, then click **Scan** (or drop/open an image) on the **Top half** card.
2. **Scan Bottom:** Slide the page along the glass so the **bottom** edge reaches the opposite end while keeping the left edge aligned, then click **Scan** on the **Bottom half** card.
3. **Merge & Save:** Both halves automatically merge once loaded (or click **Merge**). Inspect the merged preview and click **Save...** to export as PNG, JPG, or PDF.

> **Tip:** If direct WIA scanning fails, enable **Use Windows scan dialog** in the sidebar, or scan externally (e.g., with Epson Scan 2) and load both images via **Open...**.

## Installer (Windows)

Releases include **`LongPageScannerSetup.exe`**, built with [Inno Setup](https://jrsoftware.org/isinfo.php) — a per-user install under `%LOCALAPPDATA%\Programs\LongPageScanner` with Start-menu (and optional desktop) shortcuts and an uninstaller. No Python required on the target machine.

The installer is built by GitHub Actions (`.github/workflows/release.yml`, run manually via **Actions → Build and Release**): PyInstaller produces `dist\LongPageScanner.exe` (with `assets/logo.ico` as its icon and `assets/logo.png`, `assets/help1.png` and `assets/help2.png` bundled), then ISCC compiles `installer\LongPageScanner.iss` into `Output\LongPageScannerSetup.exe`, and both files are attached to the GitHub Release.

To build the installer locally you need Inno Setup 6 installed, then:

```powershell
pip install PyQt6 opencv-python numpy pywin32 pyinstaller
pyinstaller --onefile --noconsole --icon assets\logo.ico --add-data "assets\logo.png;assets" --add-data "assets\help1.png;assets" --add-data "assets\help2.png;assets" --name LongPageScanner main.py
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\LongPageScanner.iss
```

## Logo

The logo (`assets/logo.png` + `assets/logo.ico`) is generated with Pillow — a long sheet split into two halves joined at a glowing scan seam. Regenerate it (e.g. after tweaking the drawing) with:

```bash
pip install Pillow
python tools/make_logo.py
```

It is used as the app/window icon, in the sidebar, as the PyInstaller exe icon, and as the installer icon.

## Credits

Created by **Brian Carlo** — [brian0309](https://github.com/brian0309)

The name/email shown in the app's **About** dialog are baked in at build time: the workflow reads the repository variables `APP_AUTHOR_NAME` and `APP_CONTACT_EMAIL` (plus the release version), writes them to a generated `about_info.json`, and bundles it into the exe. Change them anytime with:

```bash
gh variable set APP_AUTHOR_NAME --body "Brian Carlo"
gh variable set APP_CONTACT_EMAIL --body "you@example.com"
```

When running from source (or if the variables are unset), the app falls back to the defaults in `main.py` (`ABOUT_DEFAULTS`).
