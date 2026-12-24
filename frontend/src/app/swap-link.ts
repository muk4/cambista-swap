export function swapLink(id: string, base: string): string {
  return new URL(`/swap/${id}`, base).href;
}
