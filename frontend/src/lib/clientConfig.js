import { apiJson } from "./api";

const DEFAULT_CONFIG = {
  name: "National Foods Limited",
  countryCode: "PK",
  branding: {
    appTitle: "National Foods",
    appSubtitle: "AUTONOMOUS INVOICE INTELLIGENCE",
    markText: "NF",
    logo: "/national-foods-logo.svg",
    colors: {
      brand: "#C8102E",
      brandDark: "#A50D24",
      brandLight: "#FCA5A5",
      brandSoft: "#FEF2F2",
    },
  },
  roles: [],
};

export async function fetchClientConfig() {
  try {
    const data = await apiJson("GET", "/config/client");
    if (data && data.branding) {
      return {
        ...DEFAULT_CONFIG,
        ...data,
        branding: {
          ...DEFAULT_CONFIG.branding,
          ...data.branding,
          colors: {
            ...DEFAULT_CONFIG.branding.colors,
            ...(data.branding.colors || {}),
          },
        },
      };
    }
  } catch {
    // Fall back to default branding if gateway config is unreachable.
  }
  return DEFAULT_CONFIG;
}

export function applyBrandingToDocument(clientConfig) {
  const cfg = clientConfig || DEFAULT_CONFIG;
  const root = document.documentElement;
  const colors = cfg.branding?.colors || {};
  if (colors.brand) root.style.setProperty("--nfl-red", colors.brand);
  if (colors.brandDark) root.style.setProperty("--nfl-red-hover", colors.brandDark);
  if (colors.brandLight) root.style.setProperty("--nfl-red-light", colors.brandSoft || "#fef2f2");
  if (cfg.branding?.appTitle) {
    document.title = `${cfg.branding.appTitle} · Accounts Payable AI Portal`;
  }
}

export function getDefaultClientConfig() {
  return DEFAULT_CONFIG;
}

export async function updateClientBranding(payload) {
  return apiJson("PUT", "/config/client/branding", payload);
}

export async function uploadClientLogo(file) {
  const form = new FormData();
  form.append("file", file);
  return apiJson("POST", "/config/client/logo", form);
}
