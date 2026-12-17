# Installation

## Choose an edition

**Any Image Lite** includes local tools such as Extract Frames, Frame Images, and Convert to Plane. Both editions run these tools immediately after installation. The full **Any Image** edition also includes AI tools for background removal and upscaling. Setting up the AI Server prepares a separate environment and all three default models.

## Requirements

- Blender 4.5 or later
- A Blender installation outside Microsoft Store or Steam, whose versions may have issues installing or loading dependencies

## Install the extension

### Drag into Blender

Drag the button below into the Blender window.

On the first drag, Blender asks you to add the Any Image extension repository. Confirm, then drag the button in again to install.

--8<-- "docs/includes/install.html"

### Install manually

Click **download** below the installation button to download the Zip file for your system. Keep the file zipped.

In Blender, open **Edit > Preferences > Add-ons**, choose **Install from Disk** from the menu in the top-right corner, and select the downloaded Zip file.

## Start from the clipboard

Press **Ctrl+Shift+V** in the 3D View or Node Editor (**Cmd+Shift+V** on macOS). Deselect everything first to create a new reference image or image node. Selecting just one Image Empty or image node with an editable still image replaces that image when you paste.
