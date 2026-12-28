// Date di calendario in ora LOCALE, formato ISO (YYYY-MM-DD).
//
// Il punto di questi helper e' evitare `new Date().toISOString().slice(0, 10)`:
// toISOString() e' UTC, e per un utente italiano tra la mezzanotte e l'una (o
// le due, in ora legale) restituisce la data di IERI. Su un default di form
// significa registrare un'operazione con la data sbagliata senza accorgersene.

function pad(value: number) {
  return String(value).padStart(2, "0");
}

export function formatIsoDateParts(year: number, month: number, day: number) {
  return `${year}-${pad(month)}-${pad(day)}`;
}

export function parseIsoDate(value: string) {
  const [year, month, day] = value.split("-").map(Number);
  return { year, month, day };
}

export function daysInMonth(year: number, month: number) {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

export function todayIsoDate() {
  const now = new Date();
  return formatIsoDateParts(now.getFullYear(), now.getMonth() + 1, now.getDate());
}

// Sposta una data ISO all'indietro di anni/mesi/giorni, con il giorno
// riportato dentro il mese quando serve (31 gennaio - 1 mese = 28/29 febbraio).
export function shiftIsoDate(
  baseDate: string,
  offset: { years?: number; months?: number; days?: number }
) {
  let { year, month, day } = parseIsoDate(baseDate);
  if (offset.years) {
    year -= offset.years;
    day = Math.min(day, daysInMonth(year, month));
  }
  if (offset.months) {
    const totalMonths = year * 12 + (month - 1) - offset.months;
    year = Math.floor(totalMonths / 12);
    month = (totalMonths % 12) + 1;
    day = Math.min(day, daysInMonth(year, month));
  }
  let shifted = formatIsoDateParts(year, month, day);
  if (offset.days) {
    const utcDate = new Date(`${shifted}T00:00:00Z`);
    utcDate.setUTCDate(utcDate.getUTCDate() - offset.days);
    shifted = formatIsoDateParts(
      utcDate.getUTCFullYear(),
      utcDate.getUTCMonth() + 1,
      utcDate.getUTCDate()
    );
  }
  return shifted;
}

export function isoDateDaysAgo(daysAgo: number) {
  return shiftIsoDate(todayIsoDate(), { days: daysAgo });
}
