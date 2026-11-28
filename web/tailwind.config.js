const c = (n) => `rgb(var(--${n}) / <alpha-value>)`;
const state = (n) => ({ fg: c(`${n}-fg`), bg: c(`${n}-bg`), line: c(`${n}-line`), solid: c(`${n}-solid`) });

/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        page: c("page"), panel: c("panel"), line: c("line"), ink: c("ink"), muted: c("muted"),
        accent: c("accent"), nav: c("nav"), navink: c("navink"),
        down: state("down"), warn: state("warn"), up: state("up"), paused: state("paused"), update: state("update"),
      },
      fontFamily: { sans: ['ui-sans-serif', 'system-ui', '"Segoe UI"', 'Roboto', '"Helvetica Neue"', 'Arial', 'sans-serif'], mono: ['ui-monospace', '"SF Mono"', 'Menlo', 'Consolas', 'monospace'] },
    },
  },
  plugins: [],
};
