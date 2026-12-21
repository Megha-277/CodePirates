/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  theme: {
    extend: {
      colors: {
        obsidian: '#0d0e0f',
        charcoal: '#141618',
        graphite: '#1b1d20',
        slateborder: '#2b2e33',
        warmwhite: '#f2f0eb',
        neutraltext: '#b6b2aa',
        mutedtext: '#7f7b73',
        limeaccent: '#b4e54d',
        amberwarn: '#d8a23e',
        crimsonblock: '#d85b56',
      },
      fontFamily: {
        sans: ['"Inter"', '"Segoe UI"', 'system-ui', '-apple-system', 'sans-serif'],
        mono: ['"IBM Plex Mono"', '"JetBrains Mono"', 'ui-monospace', 'SFMono-Regular', 'Consolas', 'monospace'],
      },
    },
  },
  plugins: [],
};
