export function shortenAddress(address: string): string {
  return address.replace(/^(0x)?(.{4}).+(.{4})$/u, "$1$2...$3");
}
