# AI Tools

Remove an image's background or enlarge a small texture directly in Blender. Both tools support reference images, image models created by Any Image, and image textures in materials.

On first use, follow the **Set Up Server** prompts to download the separate environment and all three default models. Once setup is complete, run the tool again. Images are processed locally, so you can work offline.

## Select an image

In the 3D View, select a reference image or image model and open the **Any Image** context menu. For a material texture, select an **Image Texture** node with an image in the Shader Editor, then open the context menu. Both workflows support still images, videos and numbered image sequences.

## Process a video or image sequence

Save the Blender project first. Set the clip length with **Frames**, the timeline position with **Start**, and the source offset with **Offset**. For example, Start 76, Offset 20 and Frames 2 place source frames 21 and 22 at timeline frames 76 and 77.

For a video, right-click and choose **Any Image > Extract Frames**. Once the PNG sequence is ready, run the tool. Press **Esc** to cancel the running job shown in the status bar. To cancel a specific job, open **Any Image > Jobs** in the 3D View sidebar and click **×** next to it.

Any Image saves PNG or EXR frames in `AnyImage/` next to the project. Each run creates a new folder, adding `.001`, `.002`, and so on when the name is already in use. Copy the sequences with the project when moving it.

## Remove Background

Choose **Remove Background** to make the background transparent. Place the subject directly into your scene, or use **Cutout** to turn it into a model. Transparent areas are excluded from the shape.

The default **Base | BiRefNet Lite** model helps preserve soft edges such as fur. If it misses part of the subject against a busy background, open **Preferences > Add-ons > Any Image > AI** and switch the background removal model to **Pro | BEN3**. On first use, click **Download** next to the model (about 432 MB). Once the download finishes, run **Remove Background** on the original image.

![Use Remove Background to remove the white background and text, keeping the pterosaur](assets/demos/remove-background.gif)

## Upscale

Choose **Upscale** to double the image dimensions. The menu shows the output size: for example, a 512 × 512 image becomes 1024 × 1024. When processing finishes, the current image or texture is updated with the enlarged result.

<!-- TODO: Landscape comparison showing detail before and after upscaling. -->

If the menu item is unavailable, check that the source image's longest edge is smaller than **Max AI Input Size** in the add-on settings.
