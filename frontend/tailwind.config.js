/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        obsidian: 'rgb(var(--color-obsidian) / <alpha-value>)',
        charcoal: 'rgb(var(--color-charcoal) / <alpha-value>)',
        graphite: 'rgb(var(--color-graphite) / <alpha-value>)',
        slateborder: 'rgb(var(--color-slateborder) / <alpha-value>)',
        warmwhite: 'rgb(var(--color-warmwhite) / <alpha-value>)',
        neutraltext: 'rgb(var(--color-neutraltext) / <alpha-value>)',
        mutedtext: 'rgb(var(--color-mutedtext) / <alpha-value>)',
        limeaccent: 'rgb(var(--color-limeaccent) / <alpha-value>)',
        accenthover: 'rgb(var(--color-accent-hover) / <alpha-value>)',
        accentink: 'rgb(var(--color-accent-ink) / <alpha-value>)',
        amberwarn: 'rgb(var(--color-amberwarn) / <alpha-value>)',
        amberink: 'rgb(var(--color-amber-ink) / <alpha-value>)',
        crimsonblock: 'rgb(var(--color-crimsonblock) / <alpha-value>)',
        crimsonink: 'rgb(var(--color-crimson-ink) / <alpha-value>)',
      },
      fontFamily: {
        sans: ['"Inter"', '"Segoe UI"', 'system-ui', '-apple-system', 'sans-serif'],
        mono: ['"IBM Plex Mono"', '"JetBrains Mono"', 'ui-monospace', 'SFMono-Regular', 'Consolas', 'monospace'],
      },
    },
  },
  plugins: [],
};
