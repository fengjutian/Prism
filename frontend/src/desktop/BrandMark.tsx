import prismMark from "./prism-mark.svg";

export function BrandMark({size = 32, className = ""}: {size?: number; className?: string}) {
  return <img src={prismMark} width={size} height={size} className={`brand-mark ${className}`} alt="" />;
}
