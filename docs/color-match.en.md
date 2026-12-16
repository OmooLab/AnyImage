# Color Match

Images in your scene have different colors? Pick one as a reference and bring the others closer to its colors and brightness for a more consistent look. Image textures in materials work too.

## Choose a reference image

Press **N** in the 3D View to open the sidebar, then go to **Any Image > Color Match**. Select a reference from the image gallery. The palette below shows its main colors.

<!-- TODO: Landscape screenshot showing the reference image and palette. -->

## Match a target image

Select the reference image object or Any Image image model you want to adjust, then right-click and choose **Any Image > Match Color Reference**. For a material texture, select an **Image Texture** node with an image in the Shader Editor, then run the tool from the context menu.

Choose different images for the reference and target. Setting a video or sequence as the reference saves a still copy of its current frame. If the target is a video, save the project, then right-click and choose **Any Image > Extract Frames**. For a sequence, preview the match on a representative frame. Confirm to apply its color mapping and strengths throughout the playback range.

Use the following controls during the preview.

| Action | Adjustment |
| --- | --- |
| Move the mouse horizontally | Color matching strength |
| Move the mouse vertically | Brightness matching strength |
| Hold **Shift** | Fine adjustment |
| Click or press **Enter** | Confirm |
| Right-click or press **Esc** | Cancel |

<!-- TODO: Landscape comparison showing the reference and the target before and after matching. -->

Transparent areas are preserved when you confirm. To try another adjustment, undo and run the tool again.
