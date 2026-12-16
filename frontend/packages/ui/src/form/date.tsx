import type {ChangeEvent, InputHTMLAttributes} from "react";
import {cx} from "../internal/cx";

type NativeDateProps = Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "value" | "onChange"> & {
  value?: string;
  onChange?: (value: string) => void;
};
function NativeDateInput({
  value,
  onChange,
  className,
  ...props
}: NativeDateProps & {type: "date" | "time" | "datetime-local"}) {
  return (
    <input
      {...props}
      value={value ?? ""}
      onChange={(event: ChangeEvent<HTMLInputElement>) => onChange?.(event.target.value)}
      className={cx("ui-input", "ui-date-input", className)}
    />
  );
}
export function DatePicker(props: NativeDateProps) {
  return <NativeDateInput {...props} type="date" />;
}
export function TimePicker(props: NativeDateProps) {
  return <NativeDateInput {...props} type="time" />;
}
export function DateTimePicker(props: NativeDateProps) {
  return <NativeDateInput {...props} type="datetime-local" />;
}
export function DateRangePicker({
  value = ["", ""],
  onChange,
  separator = "–",
  className,
  ...props
}: Omit<NativeDateProps, "value" | "onChange"> & {
  value?: [string, string];
  onChange?: (value: [string, string]) => void;
  separator?: string;
}) {
  return (
    <span className={cx("ui-date-range", className)}>
      <DatePicker {...props} value={value[0]} onChange={(start) => onChange?.([start, value[1]])} />
      <span>{separator}</span>
      <DatePicker {...props} value={value[1]} onChange={(end) => onChange?.([value[0], end])} />
    </span>
  );
}
