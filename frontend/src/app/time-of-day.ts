const format = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });

export function timeOfDay(moment: string): string {
  return format.format(new Date(moment));
}
