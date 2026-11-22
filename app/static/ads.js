/**
 * Prism Document Studio - Advertising & Monetization Engine
 * =========================================================
 * Configure your ad network here to generate revenue from your application.
 *
 * Supported Networks:
 * 1. Google AdSense (Worldwide payments to your bank account)
 * 2. Custom Affiliate / Sponsored Link (Commission per click or sale)
 * 3. EthicalAds / Carbon Ads (Developer-focused privacy-friendly ads)
 */

window.PRISM_AD_CONFIG = {
  // Set to true to show ads, false to hide
  enabled: true,

  // Network mode: "adsense" | "custom"
  network: "custom",

  // --------------------------------------------------------------------------
  // GOOGLE ADSENSE CONFIGURATION
  // --------------------------------------------------------------------------
  // 1. Sign up at https://adsense.google.com/
  // 2. Change network above to "adsense"
  // 3. Paste your client ID (e.g., "ca-pub-1234567890123456") and ad slot ID
  adsense: {
    clientId: "", // Your AdSense Publisher ID, e.g. "ca-pub-XXXXXXXXXXXXXXXX"
    slotId: "",   // Your Ad Unit Slot ID, e.g. "1234567890"
  },

  // --------------------------------------------------------------------------
  // CUSTOM AFFILIATE / SPONSOR CONFIGURATION
  // --------------------------------------------------------------------------
  // Earn affiliate commissions by promoting hosting, dev tools, or your services.
  custom: {
    title: "⚡ Prism Cloud Pro",
    description: "High-volume automated PDF pipelines with 99.99% SLA.",
    link: "https://github.com/bhagyashreebaria-max/pdfeditor",
    badge: "Ad",
    cta: "Learn More →"
  }
};

/**
 * Initializes and mounts the ad slot in the sidebar corner.
 */
function initPrismAds() {
  const container = document.getElementById("prism-ad-slot");
  if (!container || !window.PRISM_AD_CONFIG || !window.PRISM_AD_CONFIG.enabled) {
    const parent = document.getElementById("deck-ad-container");
    if (parent) parent.style.display = "none";
    return;
  }

  const cfg = window.PRISM_AD_CONFIG;

  if (cfg.network === "adsense" && cfg.adsense && cfg.adsense.clientId) {
    renderAdSense(container, cfg.adsense);
  } else {
    renderCustomAd(container, cfg.custom || {});
  }
}

function renderAdSense(container, adsenseCfg) {
  // Inject Google AdSense Script once
  if (!document.getElementById("adsense-script")) {
    const script = document.createElement("script");
    script.id = "adsense-script";
    script.async = true;
    script.src = `https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=${encodeURIComponent(adsenseCfg.clientId)}`;
    script.crossOrigin = "anonymous";
    document.head.appendChild(script);
  }

  // Create responsive Google AdSense unit
  container.innerHTML = `
    <ins class="adsbygoogle"
         style="display:block;min-width:200px;min-height:90px"
         data-ad-client="${adsenseCfg.clientId}"
         ${adsenseCfg.slotId ? `data-ad-slot="${adsenseCfg.slotId}"` : ""}
         data-ad-format="auto"
         data-full-width-responsive="true"></ins>
  `;

  try {
    (window.adsbygoogle = window.adsbygoogle || []).push({});
  } catch (err) {
    console.debug("AdSense initial render deferred:", err);
  }
}

function renderCustomAd(container, customCfg) {
  const title = customCfg.title || "⚡ Sponsored Partner";
  const desc = customCfg.description || "Advertise your tools or services to thousands of users.";
  const link = customCfg.link || "#";
  const badge = customCfg.badge || "Ad";
  const cta = customCfg.cta || "View Link →";

  container.innerHTML = `
    <a href="${link}" target="_blank" rel="noopener noreferrer" class="deck-ad-fallback">
      <div class="deck-ad-title">
        <span>${title}</span>
        <span class="deck-ad-mini-badge">${badge}</span>
      </div>
      <div class="deck-ad-desc">${desc}</div>
      <div class="deck-ad-cta">${cta}</div>
    </a>
  `;
}

// Automatically mount when DOM is ready
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initPrismAds);
} else {
  initPrismAds();
}
