export function SealLogo({ size = 34 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 64 64"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-label="LakeDive diving seal logo"
      className="shrink-0"
    >
      <defs>
        <linearGradient id="ld-sky" x1="0" y1="0" x2="64" y2="64" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#0b1f3a" />
          <stop offset="100%" stopColor="#071222" />
        </linearGradient>
        <linearGradient id="ld-water" x1="0" y1="34" x2="64" y2="64" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#38bdf8" stopOpacity="0.45" />
          <stop offset="100%" stopColor="#0d9488" stopOpacity="0.75" />
        </linearGradient>
        <linearGradient id="ld-seal" x1="14" y1="12" x2="48" y2="48" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#e0f2fe" />
          <stop offset="55%" stopColor="#7dd3fc" />
          <stop offset="100%" stopColor="#38bdf8" />
        </linearGradient>
      </defs>

      {/* Rounded badge background */}
      <rect width="64" height="64" rx="16" fill="url(#ld-sky)" stroke="#38bdf8" strokeOpacity="0.28" strokeWidth="1.5" />

      {/* Lake water surface wave */}
      <path d="M4 39 C15 34, 24 43, 35 38 C46 33, 54 40, 60 37 L60 56 C60 58.2 58.2 60 56 60 L8 60 C5.8 60 4 58.2 4 56 Z" fill="url(#ld-water)" />
      <path d="M6 39 C16 34.5, 25 42.5, 36 38 C47 33.5, 54 39.5, 58 37.5" stroke="#bae6fd" strokeOpacity="0.6" strokeWidth="1.5" strokeLinecap="round" fill="none" />

      {/* Cute chubby seal diving downward into the lake */}
      <path
        d="M15 21 C18 13, 31 11, 39 18 C45 23, 49 32, 46 41 C44 46, 37 48, 33 44 C30 41, 29 36, 25 32 C22 29, 17 28, 13 28 C11 28, 11 24, 15 21 Z"
        fill="url(#ld-seal)"
      />
      {/* Cute little tail fluke */}
      <path d="M14 23 C9 20, 8 15, 12 14 C15 13, 17 17, 17 20 Z" fill="#bae6fd" />
      {/* Playful side flipper */}
      <path d="M29 30 C24 34, 23 39, 26 40 C29 40, 32 36, 33 33 Z" fill="#38bdf8" />
      {/* Cute eye, cheek blush, and little nose */}
      <circle cx="40.5" cy="36.5" r="2.2" fill="#071527" />
      <circle cx="41.2" cy="35.8" r="0.7" fill="#ffffff" />
      <circle cx="37.5" cy="39.2" r="1.5" fill="#fb7185" fillOpacity="0.45" />
      <ellipse cx="44.2" cy="40.8" rx="2.1" ry="1.5" fill="#071527" />

      {/* Splash bubbles */}
      <circle cx="23" cy="48" r="2.6" fill="#7dd3fc" fillOpacity="0.85" />
      <circle cx="17" cy="53" r="1.7" fill="#2dd4bf" fillOpacity="0.85" />
      <circle cx="51" cy="47" r="1.6" fill="#bae6fd" fillOpacity="0.75" />
    </svg>
  );
}
