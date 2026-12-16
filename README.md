# Long Page Scanner

A desktop utility for scanning long sheets (such as Folio `8.5 x 13 in` and Legal `8.5 x 14 in`) on an A4 flatbed scanner (built for Epson L3210) by scanning the top and bottom halves and automatically stitching them together.

## Features

- **Direct Windows Scanning (WIA):** Scan directly from connected WIA scanners with configurable DPI (`150`, `200`, `300`, `600`), color mode (`Color` / `Grayscale`), or via the Windows scan dialog fallback.
- **Image Loading & Drag-and-Drop:** Load existing scans (`PNG`, `JPG`, `BMP`, `TIFF`) via **Open...** or by dragging and dropping onto the Top/Bottom preview cards.
- **Automatic Overlap Detection & Blending:** Uses OpenCV multi-band template matching (with a `cv2.Stitcher` fallback and a manual pixel-overlap option) and feathers the seam across the overlap.
- **Zoomable Preview:** Click any preview card (Top, Bottom, or Merged) to inspect the result with pan, scroll-zoom, fit, and 100% actual-size controls.
- **Export Options:** Save the merged page as `PNG`, `JPEG`, or `PDF` scaled to the selected DPI.
- **Dark & Light Themes:** Toggle between Dark and Light UI themes in the sidebar.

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
