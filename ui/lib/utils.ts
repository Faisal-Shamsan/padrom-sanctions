import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

/**
 * shadcn/ui utility — merges Tailwind classes safely.
 * Use this instead of string concatenation to avoid class conflicts
 * (e.g. `cn("p-4", conditional && "p-8")` correctly resolves to `p-8`).
 */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

/** Spreadsheet column letter for a 0-based index: 0 -> "A", 27 -> "AB". */
export function columnLetter(index: number): string {
  let letters = "";
  let n = index + 1;
  while (n > 0) {
    const remainder = (n - 1) % 26;
    letters = String.fromCharCode(65 + remainder) + letters;
    n = Math.floor((n - 1) / 26);
  }
  return letters;
}

/** "R · Birth year": tells apart columns that share a header. */
export function columnLabel(index: number, header: string | undefined): string {
  return `${columnLetter(index)} · ${header ?? ""}`;
}
