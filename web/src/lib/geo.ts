/*
 * Common proxy countries: default timezone, browser locale and the capital's
 * coordinates. Used to suggest "Vị trí & ngôn ngữ" from a proxy's expected
 * country. These are suggestions only; the admin can change every field.
 * Coordinates are the capital (or main business city) rounded to 4 decimals.
 */

export interface CountryGeo {
  code: string;
  /** Vietnamese display name. */
  name: string;
  timezone: string;
  locale: string;
  city: string;
  lat: number;
  lon: number;
}

export const COUNTRIES: readonly CountryGeo[] = [
  { code: "VN", name: "Việt Nam", timezone: "Asia/Ho_Chi_Minh", locale: "vi-VN", city: "Hà Nội", lat: 21.0285, lon: 105.8542 },
  { code: "US", name: "Hoa Kỳ", timezone: "America/New_York", locale: "en-US", city: "Washington, D.C.", lat: 38.9072, lon: -77.0369 },
  { code: "SG", name: "Singapore", timezone: "Asia/Singapore", locale: "en-SG", city: "Singapore", lat: 1.3521, lon: 103.8198 },
  { code: "TH", name: "Thái Lan", timezone: "Asia/Bangkok", locale: "th-TH", city: "Bangkok", lat: 13.7563, lon: 100.5018 },
  { code: "ID", name: "Indonesia", timezone: "Asia/Jakarta", locale: "id-ID", city: "Jakarta", lat: -6.2088, lon: 106.8456 },
  { code: "MY", name: "Malaysia", timezone: "Asia/Kuala_Lumpur", locale: "ms-MY", city: "Kuala Lumpur", lat: 3.139, lon: 101.6869 },
  { code: "PH", name: "Philippines", timezone: "Asia/Manila", locale: "en-PH", city: "Manila", lat: 14.5995, lon: 120.9842 },
  { code: "JP", name: "Nhật Bản", timezone: "Asia/Tokyo", locale: "ja-JP", city: "Tokyo", lat: 35.6762, lon: 139.6503 },
  { code: "KR", name: "Hàn Quốc", timezone: "Asia/Seoul", locale: "ko-KR", city: "Seoul", lat: 37.5665, lon: 126.978 },
  { code: "CN", name: "Trung Quốc", timezone: "Asia/Shanghai", locale: "zh-CN", city: "Bắc Kinh", lat: 39.9042, lon: 116.4074 },
  { code: "TW", name: "Đài Loan", timezone: "Asia/Taipei", locale: "zh-TW", city: "Đài Bắc", lat: 25.033, lon: 121.5654 },
  { code: "HK", name: "Hồng Kông", timezone: "Asia/Hong_Kong", locale: "zh-HK", city: "Hồng Kông", lat: 22.3193, lon: 114.1694 },
  { code: "IN", name: "Ấn Độ", timezone: "Asia/Kolkata", locale: "en-IN", city: "New Delhi", lat: 28.6139, lon: 77.209 },
  { code: "KH", name: "Campuchia", timezone: "Asia/Phnom_Penh", locale: "km-KH", city: "Phnom Penh", lat: 11.5564, lon: 104.9282 },
  { code: "LA", name: "Lào", timezone: "Asia/Vientiane", locale: "lo-LA", city: "Viêng Chăn", lat: 17.9757, lon: 102.6331 },
  { code: "MM", name: "Myanmar", timezone: "Asia/Yangon", locale: "my-MM", city: "Yangon", lat: 16.8409, lon: 96.1735 },
  { code: "BD", name: "Bangladesh", timezone: "Asia/Dhaka", locale: "bn-BD", city: "Dhaka", lat: 23.8103, lon: 90.4125 },
  { code: "PK", name: "Pakistan", timezone: "Asia/Karachi", locale: "en-PK", city: "Islamabad", lat: 33.6844, lon: 73.0479 },
  { code: "GB", name: "Vương quốc Anh", timezone: "Europe/London", locale: "en-GB", city: "London", lat: 51.5072, lon: -0.1276 },
  { code: "IE", name: "Ireland", timezone: "Europe/Dublin", locale: "en-IE", city: "Dublin", lat: 53.3498, lon: -6.2603 },
  { code: "DE", name: "Đức", timezone: "Europe/Berlin", locale: "de-DE", city: "Berlin", lat: 52.52, lon: 13.405 },
  { code: "FR", name: "Pháp", timezone: "Europe/Paris", locale: "fr-FR", city: "Paris", lat: 48.8566, lon: 2.3522 },
  { code: "ES", name: "Tây Ban Nha", timezone: "Europe/Madrid", locale: "es-ES", city: "Madrid", lat: 40.4168, lon: -3.7038 },
  { code: "IT", name: "Ý", timezone: "Europe/Rome", locale: "it-IT", city: "Roma", lat: 41.9028, lon: 12.4964 },
  { code: "NL", name: "Hà Lan", timezone: "Europe/Amsterdam", locale: "nl-NL", city: "Amsterdam", lat: 52.3676, lon: 4.9041 },
  { code: "BE", name: "Bỉ", timezone: "Europe/Brussels", locale: "nl-BE", city: "Brussels", lat: 50.8503, lon: 4.3517 },
  { code: "CH", name: "Thụy Sĩ", timezone: "Europe/Zurich", locale: "de-CH", city: "Bern", lat: 46.948, lon: 7.4474 },
  { code: "AT", name: "Áo", timezone: "Europe/Vienna", locale: "de-AT", city: "Vienna", lat: 48.2082, lon: 16.3738 },
  { code: "SE", name: "Thụy Điển", timezone: "Europe/Stockholm", locale: "sv-SE", city: "Stockholm", lat: 59.3293, lon: 18.0686 },
  { code: "PL", name: "Ba Lan", timezone: "Europe/Warsaw", locale: "pl-PL", city: "Warszawa", lat: 52.2297, lon: 21.0122 },
  { code: "PT", name: "Bồ Đào Nha", timezone: "Europe/Lisbon", locale: "pt-PT", city: "Lisbon", lat: 38.7223, lon: -9.1393 },
  { code: "CZ", name: "Séc", timezone: "Europe/Prague", locale: "cs-CZ", city: "Praha", lat: 50.0755, lon: 14.4378 },
  { code: "RO", name: "Romania", timezone: "Europe/Bucharest", locale: "ro-RO", city: "Bucharest", lat: 44.4268, lon: 26.1025 },
  { code: "RU", name: "Nga", timezone: "Europe/Moscow", locale: "ru-RU", city: "Moskva", lat: 55.7558, lon: 37.6173 },
  { code: "UA", name: "Ukraina", timezone: "Europe/Kyiv", locale: "uk-UA", city: "Kyiv", lat: 50.4501, lon: 30.5234 },
  { code: "TR", name: "Thổ Nhĩ Kỳ", timezone: "Europe/Istanbul", locale: "tr-TR", city: "Ankara", lat: 39.9334, lon: 32.8597 },
  { code: "BR", name: "Brazil", timezone: "America/Sao_Paulo", locale: "pt-BR", city: "São Paulo", lat: -23.5505, lon: -46.6333 },
  { code: "MX", name: "Mexico", timezone: "America/Mexico_City", locale: "es-MX", city: "Mexico City", lat: 19.4326, lon: -99.1332 },
  { code: "AR", name: "Argentina", timezone: "America/Argentina/Buenos_Aires", locale: "es-AR", city: "Buenos Aires", lat: -34.6037, lon: -58.3816 },
  { code: "CO", name: "Colombia", timezone: "America/Bogota", locale: "es-CO", city: "Bogotá", lat: 4.711, lon: -74.0721 },
  { code: "CL", name: "Chile", timezone: "America/Santiago", locale: "es-CL", city: "Santiago", lat: -33.4489, lon: -70.6693 },
  { code: "CA", name: "Canada", timezone: "America/Toronto", locale: "en-CA", city: "Ottawa", lat: 45.4215, lon: -75.6972 },
  { code: "AU", name: "Úc", timezone: "Australia/Sydney", locale: "en-AU", city: "Canberra", lat: -35.2809, lon: 149.13 },
  { code: "NZ", name: "New Zealand", timezone: "Pacific/Auckland", locale: "en-NZ", city: "Wellington", lat: -41.2865, lon: 174.7762 },
  { code: "AE", name: "UAE", timezone: "Asia/Dubai", locale: "ar-AE", city: "Abu Dhabi", lat: 24.4539, lon: 54.3773 },
  { code: "SA", name: "Ả Rập Xê Út", timezone: "Asia/Riyadh", locale: "ar-SA", city: "Riyadh", lat: 24.7136, lon: 46.6753 },
  { code: "IL", name: "Israel", timezone: "Asia/Jerusalem", locale: "he-IL", city: "Jerusalem", lat: 31.7683, lon: 35.2137 },
  { code: "EG", name: "Ai Cập", timezone: "Africa/Cairo", locale: "ar-EG", city: "Cairo", lat: 30.0444, lon: 31.2357 },
  { code: "ZA", name: "Nam Phi", timezone: "Africa/Johannesburg", locale: "en-ZA", city: "Pretoria", lat: -25.7479, lon: 28.2293 },
  { code: "NG", name: "Nigeria", timezone: "Africa/Lagos", locale: "en-NG", city: "Abuja", lat: 9.0765, lon: 7.3986 },
];

const BY_CODE = new Map(COUNTRIES.map((c) => [c.code, c]));

export function countryGeo(code: string | null | undefined): CountryGeo | null {
  if (!code) return null;
  return BY_CODE.get(code.toUpperCase()) ?? null;
}

let regionNames: Intl.DisplayNames | null = null;

/** "Singapore", "Việt Nam"… falls back to Intl.DisplayNames, then the code. */
export function countryName(code: string | null | undefined): string {
  if (!code) return "";
  const known = BY_CODE.get(code.toUpperCase());
  if (known) return known.name;
  try {
    regionNames ??= new Intl.DisplayNames(["vi"], { type: "region" });
    return regionNames.of(code.toUpperCase()) ?? code.toUpperCase();
  } catch {
    return code.toUpperCase();
  }
}

export const ISO2 = /^[A-Z]{2}$/;
