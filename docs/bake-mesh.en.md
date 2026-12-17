# Bake Mesh

Ready to move vertices or change the topology of a shape made from an image? **Bake Mesh** turns its current shape into a regular, editable mesh.

## How to use it

Finish adjusting the shape, select the model in **Object Mode**, then right-click and choose **Any Image > Bake Mesh**. Once it finishes, press **Tab** to enter Edit Mode and continue editing the mesh.

Bake Mesh supports **Plane**, **Depth Plane**, **Relief**, **Panorama**, and all four [Cutout](cutout.md) shapes. Keep the shape modifiers at the top of the stack and enable them for both viewport and render. Later modifiers stay in place.

<!-- TODO: Landscape demo showing mesh editing in Edit Mode after baking. -->

## The baked result

Baking applies the shape modifiers, prepares the UVs, and combines color textures into an atlas when needed. Animated textures become still images of the current frame. Undo immediately to adjust the original shape controls again.

The material keeps its nodes and connections. Color textures retain their original colors and alpha. When a normal map needs conversion, Bake Mesh creates a tangent-space map and turns off **Object Space**. You can still adjust **Normal Scale**, **Bump Scale**, roughness, and opacity in **O Texture to Layer**.

If another object uses a material or texture that needs updating, Bake Mesh makes a separate copy for the current object.
