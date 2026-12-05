export interface EthDiamondProps {
  className?: string;
  color?: string;
}

export function EthDiamond({
  className = "kibo-eth-icon",
  color = "currentColor",
}: EthDiamondProps) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      className={className}
      aria-hidden="true"
    >
      <path
        d="M12 2L4.5 12.2L12 16.5L19.5 12.2L12 2Z"
        fill={color}
        fillOpacity={0.95}
      />
      <path
        d="M12 18L4.5 13.7L12 22L19.5 13.7L12 18Z"
        fill={color}
        fillOpacity={0.65}
      />
    </svg>
  );
}

export function KiboLogo({
  className = "kibo-eth-icon",
}: EthDiamondProps) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="63 73 277 233"
      className={className}
      aria-hidden="true"
    >
      <path
        d="M 183 100
             A 50 50 0 0 1 273 117
             A 45 45 0 0 1 323 188
             A 49 49 0 0 1 272 268
             A 48 48 0 0 1 189 283
             A 50 50 0 0 1 106 241
             A 48.5 48.5 0 0 1 107 146
             A 49 49 0 0 1 183 100 Z"
        fill="#5BF227"
        stroke="#000000"
        strokeWidth="8.5"
        strokeLinejoin="round"
      />
      <ellipse cx="164" cy="158" rx="16" ry="32" fill="#000000" />
      <circle cx="170" cy="172" r="5" fill="#FFFFFF" />
      <ellipse cx="239" cy="158" rx="16" ry="32" fill="#000000" />
      <circle cx="233" cy="172" r="5" fill="#FFFFFF" />
      <ellipse cx="201.5" cy="202" rx="21" ry="18.5" fill="#000000" />
      <circle cx="207.5" cy="195" r="5.5" fill="#5BF227" />
      <circle cx="207.5" cy="195" r="3" fill="#FFFFFF" />
    </svg>
  );
}
