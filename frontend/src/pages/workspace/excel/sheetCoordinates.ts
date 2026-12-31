export const columnCount = 16384;
export const rowCount = 1048576;
export function columnLabel(index: number) {
  if (!Number.isInteger(index) || index < 0 || index >= columnCount) throw new RangeError();
  let label = "";
  for (let n = index + 1; n > 0; n = Math.floor((n - 1) / 26)) {
    label = String.fromCharCode(65 + ((n - 1) % 26)) + label;
  }
  return label;
}
export function columnIndex(label: string) {
  if (!/^[A-Z]{1,3}$/.test(label)) throw new RangeError();
  let value = 0;
  for (const letter of label) value = value * 26 + letter.charCodeAt(0) - 64;
  if (value > columnCount) throw new RangeError();
  return value - 1;
}
export function coordinate(address: string) {
  const match = /^([A-Z]{1,3})([1-9]\d{0,6})$/.exec(address);
  if (!match || Number(match[2]) > rowCount) throw new RangeError();
  return {col: columnIndex(match[1]), row: Number(match[2])};
}
