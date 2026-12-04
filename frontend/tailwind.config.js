/** @type {import('tailwindcss').Config} */

// Colours are CSS variables (index.css) so the two exposures — the dark
// "exposure" and the light glass-plate negative — are one set of class names.
const v = (name) => `rgb(var(--${name}) / <alpha-value>)`;

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        void: v("void"),
        plate: { DEFAULT: v("plate"), 2: v("plate-2") },
        line: v("line"),
        strong: v("ink-strong"),
        body: v("ink-body"),
        muted: v("ink-muted"),
        // The brightest object in the frame: primary actions and focus.
        star: { DEFAULT: v("star"), ink: v("star-ink") },
        // Emission channels. Data only: each one always means its retrieval
        // leg, so a colour on screen is never decoration.
        oiii: v("oiii"), // vector search — meaning
        halpha: v("halpha"), // graph search — relationships
        sii: v("sii"), // keyword search — exact terms
        positive: v("positive"),
        caution: v("caution"),
        danger: v("danger"),
      },
      fontFamily: {
        sans: ["Archivo Variable", "Archivo", "system-ui", "sans-serif"],
        mono: ["ui-monospace", "SFMono-Regular", "Cascadia Code", "Menlo", "monospace"],
      },
      // Twelve-to-sixteen for the working UI, then a display range that only
      // headings use. Leading tightens as size grows.
      fontSize: {
        "2xs": ["11px", "15px"],
        xs: ["12px", "17px"],
        sm: ["13px", "20px"],
        base: ["15px", "24px"],
        lg: ["17px", "26px"],
        xl: ["21px", "28px"],
        "2xl": ["28px", "33px"],
        "3xl": ["40px", "44px"],
        "4xl": ["clamp(44px, 6.4vw, 84px)", "0.98"],
      },
      borderRadius: { sm: "6px", md: "9px", lg: "12px", xl: "16px" },
      boxShadow: {
        // Offset and blurred, tinted from the void: panels sit above the gas,
        // they do not glow.
        panel: "0 1px 0 rgb(var(--line) / 0.06) inset, 0 18px 40px -24px rgb(var(--shade) / 0.7)",
        lift: "0 24px 64px -20px rgb(var(--shade) / 0.85)",
      },
      transitionTimingFunction: {
        // Strong ease-out: things arrive fast and settle, like a star reaching
        // full brightness. Drawer is the iOS sheet curve, for panels that slide.
        out: "cubic-bezier(0.23, 1, 0.32, 1)",
        "in-out": "cubic-bezier(0.77, 0, 0.175, 1)",
        drawer: "cubic-bezier(0.32, 0.72, 0, 1)",
      },
      keyframes: {
        develop: {
          from: { opacity: "0.25", filter: "blur(3px)" },
          to: { opacity: "1", filter: "blur(0)" },
        },
        fade: { from: { opacity: "0" } },
        "slide-in-right": {
          from: { transform: "translateX(24px)", opacity: "0" },
          to: { transform: "translateX(0)", opacity: "1" },
        },
        "slide-in-left": {
          from: { transform: "translateX(-24px)", opacity: "0" },
          to: { transform: "translateX(0)", opacity: "1" },
        },
        "slide-out-left": {
          to: { transform: "translateX(-24px)", opacity: "0" },
        },
        "slide-in-up": {
          from: { transform: "translateY(10px)", opacity: "0" },
          to: { transform: "translateY(0)", opacity: "1" },
        },
        "sheet-in": {
          from: { transform: "translateY(24px)", opacity: "0" },
          to: { transform: "translateY(0)", opacity: "1" },
        },
        "sheet-out": {
          to: { transform: "translateY(24px)", opacity: "0" },
        },
        twinkle: {
          "0%, 100%": { opacity: "1" },
          "50%": { opacity: "0.45" },
        },
        spin: { to: { transform: "rotate(360deg)" } },
        scan: {
          from: { transform: "translateX(-100%)" },
          to: { transform: "translateX(100%)" },
        },
      },
      animation: {
        develop: "develop 420ms cubic-bezier(0.23, 1, 0.32, 1) both",
        "slide-in-right": "slide-in-right 320ms cubic-bezier(0.32, 0.72, 0, 1) both",
        "slide-out-right": "slide-out-right 200ms cubic-bezier(0.23, 1, 0.32, 1) both",
        "slide-in-left": "slide-in-left 320ms cubic-bezier(0.32, 0.72, 0, 1) both",
        "slide-out-left": "slide-out-left 200ms cubic-bezier(0.23, 1, 0.32, 1) both",
        "slide-in-up": "slide-in-up 240ms cubic-bezier(0.23, 1, 0.32, 1) both",
        "sheet-in": "sheet-in 320ms cubic-bezier(0.32, 0.72, 0, 1) both",
        "sheet-out": "sheet-out 200ms cubic-bezier(0.23, 1, 0.32, 1) both",
        twinkle: "twinkle 1.6s ease-in-out infinite",
        scan: "scan 1.8s cubic-bezier(0.45, 0, 0.55, 1) infinite",
      },
    },
  },
  plugins: [],
};
