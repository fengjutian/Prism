import {CalendarDays, ChevronLeft, ChevronRight} from "lucide-react";
import {useMemo, useState, type InputHTMLAttributes, type ReactNode} from "react";
import {Button} from "./button";
import {Popover} from "../overlay/popover";
import {cx} from "../internal/cx";
import {useUiLocale} from "../internal/locale";

export type DisabledDate = (date: Date) => boolean;
export type DatePickerProps = Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "value" | "onChange"> & {
  value?: string;
  onChange?: (value: string) => void;
  disabledDate?: DisabledDate;
  timezone?: string;
  format?: Intl.DateTimeFormatOptions;
  presets?: {label: ReactNode; value: string}[];
};
const iso = (date: Date) =>
  `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
const parse = (value?: string) => (value ? new Date(`${value}T00:00:00`) : new Date());
export function Calendar({
  value,
  onChange,
  disabledDate,
  month: monthProp,
  onMonthChange,
}: {
  value?: string;
  onChange?: (value: string) => void;
  disabledDate?: DisabledDate;
  month?: Date;
  onMonthChange?: (month: Date) => void;
}) {
  const [localMonth, setLocalMonth] = useState(() => parse(value));
  const month = monthProp ?? localMonth;
  const setMonth = (next: Date) => {
    if (!monthProp) setLocalMonth(next);
    onMonthChange?.(next);
  };
  const days = useMemo(() => {
    const first = new Date(month.getFullYear(), month.getMonth(), 1);
    const start = new Date(first);
    start.setDate(1 - first.getDay());
    return Array.from({length: 42}, (_, index) => {
      const day = new Date(start);
      day.setDate(start.getDate() + index);
      return day;
    });
  }, [month]);
  return (
    <div className="ui-calendar">
      <header>
        <Button
          type="text"
          aria-label="Previous month"
          onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() - 1, 1))}
        >
          <ChevronLeft size={15} />
        </Button>
        <strong>{month.toLocaleDateString(undefined, {month: "long", year: "numeric"})}</strong>
        <Button
          type="text"
          aria-label="Next month"
          onClick={() => setMonth(new Date(month.getFullYear(), month.getMonth() + 1, 1))}
        >
          <ChevronRight size={15} />
        </Button>
      </header>
      <div className="ui-calendar-week">
        {["S", "M", "T", "W", "T", "F", "S"].map((label, index) => (
          <span key={`${label}-${index}`}>{label}</span>
        ))}
      </div>
      <div className="ui-calendar-grid">
        {days.map((day) => {
          const key = iso(day);
          return (
            <button
              type="button"
              key={key}
              disabled={disabledDate?.(day)}
              className={cx(
                day.getMonth() !== month.getMonth() && "is-outside",
                key === value && "is-selected",
              )}
              onClick={() => onChange?.(key)}
            >
              {day.getDate()}
            </button>
          );
        })}
      </div>
    </div>
  );
}
export function DatePicker({
  value,
  onChange,
  disabledDate,
  timezone,
  format,
  presets,
  className,
  placeholder,
  ...props
}: DatePickerProps) {
  const locale = useUiLocale();
  const display = value
    ? new Intl.DateTimeFormat(undefined, {
        timeZone: timezone,
        year: "numeric",
        month: "short",
        day: "numeric",
        ...format,
      }).format(parse(value))
    : (placeholder ?? locale.datePlaceholder);
  return (
    <Popover
      trigger={
        <button
          type="button"
          className={cx("ui-input", "ui-date-trigger", className)}
          disabled={props.disabled}
        >
          <span>{display}</span>
          <CalendarDays size={15} />
        </button>
      }
    >
      <Calendar value={value} disabledDate={disabledDate} onChange={onChange} />
      {presets && (
        <div className="ui-date-presets">
          {presets.map((preset) => (
            <Button key={String(preset.label)} type="text" onClick={() => onChange?.(preset.value)}>
              {preset.label}
            </Button>
          ))}
        </div>
      )}
    </Popover>
  );
}
export function TimePicker({
  value,
  onChange,
  className,
  ...props
}: Omit<DatePickerProps, "disabledDate" | "presets" | "timezone" | "format">) {
  return (
    <input
      {...props}
      type="time"
      value={value ?? ""}
      onChange={(event) => onChange?.(event.target.value)}
      className={cx("ui-input", "ui-date-input", className)}
    />
  );
}
export function DateTimePicker({
  value,
  onChange,
  className,
  ...props
}: Omit<DatePickerProps, "disabledDate" | "presets" | "timezone" | "format">) {
  return (
    <input
      {...props}
      type="datetime-local"
      value={value ?? ""}
      onChange={(event) => onChange?.(event.target.value)}
      className={cx("ui-input", "ui-date-input", className)}
    />
  );
}
export function DateRangePicker({
  value = ["", ""],
  onChange,
  disabledDate,
  presets,
  className,
}: {
  value?: [string, string];
  onChange?: (value: [string, string]) => void;
  disabledDate?: DisabledDate;
  presets?: {label: ReactNode; value: [string, string]}[];
  className?: string;
}) {
  return (
    <div className={cx("ui-date-range-picker", className)}>
      <div className="ui-date-range">
        <DatePicker
          value={value[0]}
          disabledDate={disabledDate}
          onChange={(start) => onChange?.([start, value[1]])}
        />
        <span>–</span>
        <DatePicker
          value={value[1]}
          disabledDate={(date) => Boolean(disabledDate?.(date) || (value[0] && iso(date) < value[0]))}
          onChange={(end) => onChange?.([value[0], end])}
        />
      </div>
      {presets && (
        <div className="ui-date-presets">
          {presets.map((preset) => (
            <Button key={String(preset.label)} onClick={() => onChange?.(preset.value)}>
              {preset.label}
            </Button>
          ))}
        </div>
      )}
    </div>
  );
}
