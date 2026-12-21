// Resolve the renderer's additional glyph data from this same local directory.
(() => {
  const base = new URL(".", document.currentScript.src);
  window.MathJax = {
    loader: {
      paths: {
        mathjax: base.href,
        fonts: new URL("fonts/", base).href,
      },
    },
    output: { fontPath: new URL("fonts/mathjax-newcm-font", base).href },
    svg: { fontCache: "local" },
    options: {
      enableMenu: false,
      enableEnrichment: false,
      enableSpeech: false,
      enableBraille: false,
      enableExplorer: false,
      menuOptions: { settings: { enrich: false, speech: false, braille: false } },
    },
  };
})();
