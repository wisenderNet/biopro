/** Configuración de Tailwind CSS para BioControl.
 *  Recompilar tras cambiar clases en templates o app.js:
 *    npm install && npm run build:css
 */
module.exports = {
  content: [
    "./app/templates/**/*.html",
    "./app/static/js/**/*.js",
  ],
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        brand: { 50: "#f0fdf4", 500: "#10b981", 600: "#059669", 700: "#047857", 800: "#065f46", 900: "#064e3b" },
        zkblue: { 50: "#eef3ff", 100: "#dbe5ff", 200: "#bfd2ff", 500: "#10329c", 600: "#001B71", 700: "#00155a", 800: "#001044", 900: "#000b2e" },
        zkorange: { 50: "#fff7ed", 100: "#ffedd5", 200: "#fed7aa", 500: "#EE7623", 600: "#d86113", 700: "#b34a0a", 800: "#923b0c", 900: "#76310e" },
      },
    },
  },
  plugins: [],
};
