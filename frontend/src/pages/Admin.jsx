import React, { useEffect, useMemo, useState } from "react";
import { Navigate } from "react-router-dom";
import { canAdmin } from "../lib/config";
import {
  applyBrandingToDocument,
  fetchClientConfig,
  updateClientBranding,
  uploadClientLogo,
} from "../lib/clientConfig";
import "../reference-portal.css";

export default function Admin({ session, clientConfig, setClientConfig, showToast }) {
  const allowed = canAdmin(session);
  const branding = clientConfig?.branding || {};
  const colors = branding.colors || {};

  const [form, setForm] = useState({
    name: clientConfig?.name || "",
    appTitle: branding.appTitle || "",
    appSubtitle: branding.appSubtitle || "",
    markText: branding.markText || "",
    brand: colors.brand || "#C8102E",
    brandDark: colors.brandDark || "#A50D24",
  });
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [logoPreview, setLogoPreview] = useState(branding.logo || "");

  useEffect(() => {
    setForm({
      name: clientConfig?.name || "",
      appTitle: branding.appTitle || "",
      appSubtitle: branding.appSubtitle || "",
      markText: branding.markText || "",
      brand: colors.brand || "#C8102E",
      brandDark: colors.brandDark || "#A50D24",
    });
    setLogoPreview(branding.logo || "");
  }, [clientConfig]);

  const previewTitle = useMemo(
    () => form.appTitle || "National Foods",
    [form.appTitle]
  );

  if (!allowed) {
    return <Navigate to="/" replace />;
  }

  function setField(key, value) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function applyConfig(next) {
    setClientConfig?.(next);
    applyBrandingToDocument(next);
    setLogoPreview(next?.branding?.logo || "");
  }

  async function saveBranding(e) {
    e.preventDefault();
    setSaving(true);
    try {
      const updated = await updateClientBranding({
        name: form.name.trim(),
        appTitle: form.appTitle.trim(),
        appSubtitle: form.appSubtitle.trim(),
        markText: form.markText.trim(),
        brand: form.brand,
        brandDark: form.brandDark,
      });
      const merged = {
        ...(clientConfig || {}),
        ...updated,
        branding: {
          ...(clientConfig?.branding || {}),
          ...(updated?.branding || {}),
          colors: {
            ...(clientConfig?.branding?.colors || {}),
            ...(updated?.branding?.colors || {}),
          },
        },
      };
      await applyConfig(merged);
      showToast?.("Branding saved");
    } catch (err) {
      showToast?.(err?.message || "Could not save branding");
    } finally {
      setSaving(false);
    }
  }

  async function onLogoChange(e) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setUploading(true);
    try {
      const updated = await uploadClientLogo(file);
      const refreshed = (await fetchClientConfig()) || {
        ...(clientConfig || {}),
        ...updated,
        branding: {
          ...(clientConfig?.branding || {}),
          ...(updated?.branding || {}),
        },
      };
      // Bust browser cache for the same custom-logo path.
      if (refreshed.branding?.logo) {
        const base = refreshed.branding.logo.split("?")[0];
        refreshed.branding.logo = `${base}?v=${Date.now()}`;
      }
      await applyConfig(refreshed);
      showToast?.("Logo updated — used in header and first-load loader");
    } catch (err) {
      showToast?.(err?.message || "Could not upload logo");
    } finally {
      setUploading(false);
    }
  }

  return (
    <div className="ref-admin-page">
      <section className="ref-admin-hero">
        <div>
          <p className="ref-admin-eyebrow">AP Console · Admin</p>
          <h1>Branding</h1>
          <p className="ref-admin-sub">
            Update the org name, header titles, brand color, and logo. Changes are saved to the
            client profile files (no database). The logo also drives the first-load loader.
          </p>
        </div>
        <div className="ref-admin-preview-card" style={{ borderColor: form.brand }}>
          <div className="ref-admin-preview-brand">
            {logoPreview ? (
              <img src={logoPreview} alt={previewTitle} />
            ) : (
              <span className="ref-admin-preview-mark">{form.markText || "NF"}</span>
            )}
            <div>
              <strong>{previewTitle}</strong>
              <span>{form.appSubtitle || "AUTONOMOUS INVOICE INTELLIGENCE"}</span>
            </div>
          </div>
          <div className="ref-admin-preview-bar" style={{ background: form.brand }} />
        </div>
      </section>

      <form className="ref-admin-form" onSubmit={saveBranding}>
        <label>
          Organization name
          <input
            value={form.name}
            onChange={(e) => setField("name", e.target.value)}
            maxLength={120}
            required
          />
        </label>
        <label>
          App title (header)
          <input
            value={form.appTitle}
            onChange={(e) => setField("appTitle", e.target.value)}
            maxLength={80}
            required
          />
        </label>
        <label>
          App subtitle
          <input
            value={form.appSubtitle}
            onChange={(e) => setField("appSubtitle", e.target.value)}
            maxLength={160}
            required
          />
        </label>
        <label>
          Mark text
          <input
            value={form.markText}
            onChange={(e) => setField("markText", e.target.value)}
            maxLength={8}
            required
          />
        </label>
        <div className="ref-admin-color-row">
          <label>
            Brand color
            <input
              type="color"
              value={form.brand}
              onChange={(e) => setField("brand", e.target.value)}
            />
          </label>
          <label>
            Brand dark
            <input
              type="color"
              value={form.brandDark}
              onChange={(e) => setField("brandDark", e.target.value)}
            />
          </label>
        </div>

        <div className="ref-admin-actions">
          <button type="submit" className="ref-btn-approve" disabled={saving}>
            {saving ? "Saving…" : "Save branding"}
          </button>
        </div>
      </form>

      <section className="ref-admin-logo-card">
        <h2>Logo</h2>
        <p>PNG, JPG, or SVG up to 2 MB. Shown top-left and on the first-load splash.</p>
        <div className="ref-admin-logo-row">
          {logoPreview ? <img src={logoPreview} alt="Current logo" className="ref-admin-logo-thumb" /> : null}
          <label className="ref-btn-edit ref-admin-upload">
            {uploading ? "Uploading…" : "Upload logo"}
            <input type="file" accept=".png,.jpg,.jpeg,.svg,image/png,image/jpeg,image/svg+xml" hidden disabled={uploading} onChange={onLogoChange} />
          </label>
        </div>
      </section>
    </div>
  );
}
