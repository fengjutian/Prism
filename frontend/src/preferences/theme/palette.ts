export type Mode = "system" | "light" | "dark";
export type PaletteTheme = `${Mode}:#${string}`;

export function isPalette(value: unknown): value is PaletteTheme {
  return typeof value === "string" && /^(system|light|dark):#[0-9a-f]{6}$/.test(value);
}

export function paletteParts(value: string) {
  if (!isPalette(value)) return null;
  return {mode: value.split(":")[0] as Mode, color: value.slice(-7)};
}

function channels(hex: string) {
  return [1, 3, 5].map((i) => Number.parseInt(hex.slice(i, i + 2), 16));
}

function mix(hex: string, target: string, weight: number) {
  const end = channels(target);
  return (
    "#" +
    channels(hex)
      .map((n, i) =>
        Math.round(n + (end[i] - n) * weight)
          .toString(16)
          .padStart(2, "0"),
      )
      .join("")
  );
}

function luminance(hex: string) {
  const [r, g, b] = channels(hex).map((n) => (n <= 10 ? n / 3294.6 : ((n / 255 + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function paletteTokens(color: string, dark: boolean) {
  const base = dark ? "#101318" : "#ffffff";
  const ink = dark ? "#ffffff" : "#000000";
  const tint = (weight: number) => mix(base, color, weight);
  const soft = tint(dark ? 0.16 : 0.15);
  const limit = luminance(soft) + 0.05;
  let accent = color;
  for (let step = 1; step <= 20; step++) {
    const ratio = (luminance(accent) + 0.05) / limit;
    if ((dark ? ratio : 1 / ratio) >= 4.5) break;
    accent = mix(color, ink, step / 20);
  }
  return {
    "--surface": tint(dark ? 0.055 : 0.018),
    "--subtle": tint(dark ? 0.012 : 0.065),
    "--accent-soft": soft,
    "--accent": accent,
    "--accent-hover": mix(accent, ink, 0.16),
    "--on-accent": dark ? "#000000" : "#ffffff",
    "--line": mix(soft, ink, 0.09),
    "--card-line": mix(soft, ink, 0.075),
    "--input-line": mix(soft, ink, 0.3),
    "--ink": mix(soft, ink, 0.87),
    "--muted": mix(soft, ink, 0.62),
    "--focus-ring": `${accent}45`,
  };
}
