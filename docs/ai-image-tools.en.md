# AI Tools

Remove an image's background or enlarge a small texture directly in Blender. Both tools support reference images, image models created by Any Image, and image textures in materials.

On first use, follow the **Set Up AI Server** prompts to download the required environment and models. Once setup is complete, run the tool again. Images are processed locally, so you can work offline.

## Select an image

In the 3D View, select a reference image or image model and open the **Any Image** context menu. For a material texture, select an **Image Texture** node with an image in the Shader Editor, then open the context menu. Both workflows support still images, videos and numbered image sequences.

## Process a video or image sequence

Save the Blender project first. Set the clip length with **Frames**, the timeline position with **Start**, and the source offset with **Offset**. For example, Start 76, Offset 20 and Frames 2 place source frames 21 and 22 at timeline frames 76 and 77.

Any Image saves PNG or EXR frames in the `AnyImage/` folder next to the project. Repeating the same operation on media with the same name replaces the previous sequence once processing succeeds. Copy the sequences with the project when moving it.

## Remove Background

Choose **Remove Background** to make the background transparent. Place the subject directly into your scene, or use **Cutout** to turn it into a model. Transparent areas are excluded from the shape.

![Use Remove Background to remove the white background and text, keeping the pterosaur](assets/demos/remove-background.gif)

## Upscale

Choose **Upscale** to double the image dimensions. The menu shows the output size: for example, a 512 × 512 image becomes 1024 × 1024. When processing finishes, the current image or texture is updated with the enlarged result.

<!-- TODO: Landscape comparison showing detail before and after upscaling. -->

If the menu item is unavailable, check that the source image's longest edge is smaller than **Max AI Input Size** in the add-on settings.
