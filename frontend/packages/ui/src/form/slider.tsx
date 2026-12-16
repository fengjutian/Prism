import {Slider as BaseSlider} from "@base-ui/react/slider";
import {cx} from "../internal/cx";

export function Slider({
  min = 0,
  max = 100,
  step = 1,
  value,
  defaultValue,
  onChange,
  onAfterChange,
  disabled,
  className,
  tooltip,
}: {
  min?: number;
  max?: number;
  step?: number;
  value?: number;
  defaultValue?: number;
  onChange?: (value: number) => void;
  onAfterChange?: (value: number) => void;
  disabled?: boolean;
  className?: string;
  tooltip?: {formatter?: (value: number) => string};
}) {
  return (
    <BaseSlider.Root
      min={min}
      max={max}
      step={step}
      value={value}
      defaultValue={defaultValue}
      disabled={disabled}
      onValueChange={onChange}
      onValueCommitted={onAfterChange}
      className={cx("ui-slider", className)}
    >
      <BaseSlider.Control>
        <BaseSlider.Track>
          <BaseSlider.Indicator />
        </BaseSlider.Track>
        <BaseSlider.Thumb aria-label={tooltip?.formatter?.(value ?? defaultValue ?? min)} />
      </BaseSlider.Control>
    </BaseSlider.Root>
  );
}
