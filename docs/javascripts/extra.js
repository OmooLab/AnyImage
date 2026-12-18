const INDEX_URL = new URL("https://extensions.omoolab.xyz/index.json");
const INSTALL_PLATFORMS = { win: "windows-x64", mac: "macos-arm64", lin: "linux-x64" };

async function initInstall() {
  const container = document.querySelector(".anyimage-install");
  const platform = INSTALL_PLATFORMS[navigator.platform.toLowerCase().slice(0, 3)];
  if (!container || !platform) return;

  const response = await fetch(INDEX_URL, { cache: "no-cache" });
  if (!response.ok) return;

  const { data } = await response.json();
  const item = data.find(entry => entry.id === "anyimage" && entry.platforms?.includes(platform));
  if (!item?.archive_url) return;

  const archive = new URL(item.archive_url, INDEX_URL);
  if (archive.origin !== INDEX_URL.origin) return;

  const drag = new URL(archive);
  drag.search = new URLSearchParams({
    repository: "./index.json",
    blender_version_min: item.blender_version_min,
    platforms: item.platforms.join(","),
    python_versions: item.python_versions.join(","),
  });

  const download = container.querySelector(".anyimage-install-note a");
  archive.searchParams.set("download", "1");
  download.href = archive.href;
  download.download = archive.pathname.split("/").pop();
  download.textContent = "Download";

  const group = container.querySelector(".anyimage-install-group");
  const button = group.querySelector("button");
  button.addEventListener("dragstart", event => {
    event.dataTransfer.setData("text/plain", drag.href);
    event.dataTransfer.effectAllowed = "copy";
    group.classList.add("is-dragging");
  });
  button.addEventListener("dragend", () => group.classList.remove("is-dragging"));
  group.hidden = false;
}

initInstall().catch(console.warn);
