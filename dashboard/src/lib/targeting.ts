// Who can take part in an experiment. null: no limit.
export interface Targeting {
  countries: string[] | null; // two-letter codes
  devices: string[] | null;
  max_account_age_days: number | null; // 0: new users only
}

// The attributes that make a user eligible or not. null: unknown, and it depends on it.
export type Reasons = Record<string, string | number | boolean | null>;

// What the Builder's fields hold. Empty means no limit.
export const NO_RULES = { countries: "", devices: [] as string[], days: "" };

export const toTargeting = ({ countries, devices, days }: typeof NO_RULES): Targeting => {
  const codes = countries.split(/[\s,;]+/).filter(Boolean);
  return {
    countries: codes.length ? codes : null,
    devices: devices.length ? devices : null,
    max_account_age_days: days === "" ? null : Number(days),
  };
};

// "" if everybody can take part.
export function describeRules({ countries, devices, max_account_age_days: days }: Targeting): string {
  const age = days === 0 ? "new users" : days && `accounts up to ${days} days old`;
  const rules = [countries?.join(", "), devices?.join(", "), age].filter(Boolean);
  return rules.length ? `Only ${rules.join(" · ")}` : "";
}

const ATTRIBUTES: Record<string, string> = {
  country: "country", device_type: "device", account_age_days: "account age in days",
};

export const describeReasons = (reasons: Reasons): string =>
  Object.entries(reasons)
    .map(([name, value]) => {
      if (name in ATTRIBUTES) return `${ATTRIBUTES[name]}: ${value ?? "unknown"}`;
      return name === "imported" ? "imported from a file" : "open to everybody";
    })
    .join(", ");
