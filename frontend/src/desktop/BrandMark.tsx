import {useId} from "react";

/** Open-source Lucide "bot" geometry inside an Agent Platform app mark. */
export function BrandMark({size = 32, className = ""}:{size?: number;className?: string}) {
  const gradientId = `brand-${useId().replaceAll(":", "")}`;
  return <svg width={size} height={size} viewBox="0 0 40 40"
    className={`brand-mark ${className}`} role="img" aria-label="Agent Platform">
    <defs>
      <linearGradient id={gradientId} x1="4" y1="2" x2="36" y2="38" gradientUnits="userSpaceOnUse">
        <stop stopColor="#12a97f"/>
        <stop offset=".55" stopColor="#087f5b"/>
        <stop offset="1" stopColor="#07513f"/>
      </linearGradient>
    </defs>
    <rect width="40" height="40" rx="11" fill={`url(#${gradientId})`}/>
    <g transform="translate(8 8) scale(1)" fill="none" stroke="#fff" strokeWidth="1.65"
      strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 8V4H8"/>
      <rect width="16" height="12" x="4" y="8" rx="2"/>
      <path d="M2 14h2"/>
      <path d="M20 14h2"/>
      <path d="M15 13v2"/>
      <path d="M9 13v2"/>
    </g>
    <circle cx="31.5" cy="8.5" r="3.2" fill="#f7c948" stroke="#0b6a50" strokeWidth="1"/>
  </svg>;
}
