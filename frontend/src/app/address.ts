export function shortenAddress(address: string): string {
  return address.replace(/^(0x)?(.{4}).+(.{4})$/u, "$1$2...$3");
}

export function takeAddress(field: HTMLTextAreaElement): string {
  const address = field.value.replace(/\s/gu, "");

  if (address !== field.value) {
    field.value = address;
  }

  return address;
}
