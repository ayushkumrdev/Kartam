// Images imported by the overlay resolve to their URL (Vite).
declare module "*.png" {
  const src: string;
  export default src;
}
