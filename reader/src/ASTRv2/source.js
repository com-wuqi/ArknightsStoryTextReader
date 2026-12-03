const IMAGES_SRC_REPOS = {
  Aceship: "https://raw.githubusercontent.com/Aceship/Arknight-Images/main",
  fexli: "https://raw.githubusercontent.com/fexli/ArknightsResource/main",
};

export const STORY_SERVERS = ["zh_CN", "en_US", "ko_KR", "ja_JP", "zh_TW"];
export const IMAGE_PLACEHOLDER = "/images/avg/placeholder.svg";

const AVG_CATEGORIES = ["backgrounds", "images"];
let avgManifest;

function getAvgManifest() {
  avgManifest ??= fetch("/images/avg/manifest.json", { mode: "same-origin", redirect: "error" })
    .then(async (response) => {
      const type = response.headers.get("content-type") || "";
      if (!response.ok || !/^application\/json(?:\s*;|$)/i.test(type)) return null;
      const { images } = await response.json();
      if (!AVG_CATEGORIES.every((category) => Array.isArray(images?.[category]))) return null;
      return Object.fromEntries(AVG_CATEGORIES.map((category) => [category, new Set(images[category])]));
    }).catch(() => null);
  return avgManifest;
}

export async function resolveAvgUrl(imgtype, image, { requireManifest = false } = {}) {
  const id = normalizeImageId(image);
  if (!id || !AVG_CATEGORIES.includes(imgtype)) return IMAGE_PLACEHOLDER;

  const manifest = await getAvgManifest();
  if (manifest ? !manifest[imgtype].has(id) : requireManifest) return IMAGE_PLACEHOLDER;
  return `/images/avg/${imgtype}/${id}.png`;
}

export async function getExportImageUrl(prop, image) {
  const imgtype = ["background", "backgroundtween"].includes(prop) ? "backgrounds"
    : prop === "image" ? "images" : null;
  const path = await resolveAvgUrl(imgtype, image, { requireManifest: true });
  return new URL(path, window.location.origin).href;
}

export function normalizeImageId(image) {
  return typeof image === "string" && /^[A-Za-z0-9_-]+$/.test(image)
    ? image.toLowerCase()
    : null;
}

async function getData(server, path) {
  const relativePath = path.replace(/^\//, "");
  const parts = relativePath.split("/");
  const isRootLog = server === "" && relativePath === "log.json";
  if ((!isRootLog && !STORY_SERVERS.includes(server)) ||
      parts.some((part) => !part || part === "." || part === ".." || /[\\\u0000-\u001f]/.test(part))) {
    throw new Error(`Invalid data path: ${server}/${relativePath}`);
  }

  const url = `/data/${isRootLog ? "" : `${server}/`}${parts.map(encodeURIComponent).join("/")}`;
  const isJson = relativePath.endsWith(".json");
  const isText = relativePath.endsWith(".txt");
  if (!isJson && !isText) throw new Error(`Unsupported data format: ${url}`);

  let response;
  try {
    response = await fetch(url, { mode: "same-origin", redirect: "error" });
  } catch {
    throw new Error(`Could not load ${url}: network error or unexpected redirect.`);
  }
  if (!response.ok) throw new Error(`Could not load ${url}: HTTP ${response.status}.`);

  const type = response.headers.get("content-type")?.split(";", 1)[0].trim().toLowerCase();
  const expectedType = isJson ? "JSON" : "plain text";
  const validType = isJson
    ? type === "application/json" || /^application\/[\w.+-]+\+json$/.test(type ?? "")
    : type === "text/plain";
  if (!validType) {
    throw new Error(`Could not load ${url}: expected ${expectedType}, got ${type || "no Content-Type"}.`);
  }

  try {
    if (isJson) return await response.json();
    const text = await response.text();
    if (!/^\s*(?:<!doctype\s+html\b|<(?:html|head|body)\b)/i.test(text)) return text;
  } catch {
    throw new Error(`Could not read ${url}: invalid ${expectedType} response.`);
  }
  throw new Error(`Could not load ${url}: received HTML instead of ${expectedType}.`);
}

export default {
  getEquipUrl(repo, uniEquipId) {
    if (repo == "Aceship") {
      return `${IMAGES_SRC_REPOS[repo]}/equip/icon/${uniEquipId}.png`;
    } else if (repo == "fexli") {
      return `${IMAGES_SRC_REPOS[repo]}/equip/${uniEquipId}.png`;
    }
  },
  getAvatarUrl(repo, charId) {
    if (repo == "Aceship") {
      return `${IMAGES_SRC_REPOS[repo]}/avatars/${charId}.png`;
    } else if (repo == "fexli") {
      return `${IMAGES_SRC_REPOS[repo]}/avatar/ASSISTANT/${charId}.png`;
    }
  },
  getData,
};
