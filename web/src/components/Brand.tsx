/** ProfileHub mark: stacked profile cards. Own artwork, theme-aware. */
export function BrandMark({ size = 28 }: { size?: number }) {
  return (
    <svg className="brand-mark" width={size} height={size} viewBox="0 0 32 32" aria-hidden focusable="false">
      <rect width="32" height="32" rx="8" fill="var(--accent)" />
      <rect x="8" y="7" width="16" height="6" rx="2" fill="#fff" opacity="0.55" />
      <rect x="6" y="11" width="20" height="14" rx="3" fill="#fff" />
      <circle cx="12" cy="18" r="2.6" fill="var(--accent)" />
      <rect x="16.5" y="15.6" width="6.5" height="1.9" rx="0.95" fill="var(--accent)" opacity="0.85" />
      <rect x="16.5" y="19.4" width="4.5" height="1.9" rx="0.95" fill="var(--accent)" opacity="0.55" />
    </svg>
  );
}
