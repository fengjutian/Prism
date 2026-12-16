import {
  cloneElement,
  createContext,
  isValidElement,
  useContext,
  useMemo,
  useState,
  type FormEvent,
  type ReactElement,
  type ReactNode,
} from "react";
import {Field} from "./field";

type FormValues = Record<string, unknown>;
type FormErrors = Record<string, ReactNode>;
type FormContextValue = {
  values: FormValues;
  errors: FormErrors;
  setValue: (name: string, value: unknown) => void;
};
const FormContext = createContext<FormContextValue | null>(null);

export type FormProps<T extends FormValues = FormValues> = {
  initialValues?: Partial<T>;
  values?: Partial<T>;
  validate?: (values: T) => FormErrors | Promise<FormErrors>;
  onSubmit?: (values: T) => void | Promise<void>;
  children: ReactNode;
  className?: string;
};

export function Form<T extends FormValues = FormValues>({
  initialValues,
  values: controlled,
  validate,
  onSubmit,
  children,
  className,
}: FormProps<T>) {
  const [localValues, setLocalValues] = useState<FormValues>(initialValues ?? {});
  const [errors, setErrors] = useState<FormErrors>({});
  const values = (controlled ?? localValues) as T;
  const context = useMemo<FormContextValue>(
    () => ({
      values,
      errors,
      setValue: (name, value) => setLocalValues((current) => ({...current, [name]: value})),
    }),
    [values, errors],
  );
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const nextErrors = (await validate?.(values)) ?? {};
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length === 0) await onSubmit?.(values);
  };
  return (
    <FormContext.Provider value={context}>
      <form className={className ?? "ui-form"} noValidate onSubmit={submit}>
        {children}
      </form>
    </FormContext.Provider>
  );
}

export type FormItemProps = {
  name: string;
  label?: ReactNode;
  extra?: ReactNode;
  required?: boolean;
  children: ReactNode;
  className?: string;
};
export function FormItem({name, label, extra, required, children, className}: FormItemProps) {
  const form = useContext(FormContext);
  if (!form)
    return (
      <Field label={label} extra={extra} required={required} className={className}>
        {children}
      </Field>
    );
  const control = isValidElement(children)
    ? cloneElement(children as ReactElement<Record<string, unknown>>, {
        value: form.values[name] ?? (children.props as Record<string, unknown>).value ?? "",
        onChange: (event: unknown) => {
          (children.props as {onChange?: (event: unknown) => void}).onChange?.(event);
          const target = (event as {target?: {type?: string; value?: unknown; checked?: boolean}})?.target;
          form.setValue(name, target?.type === "checkbox" ? target.checked : (target?.value ?? event));
        },
      })
    : children;
  return (
    <Field label={label} extra={extra} error={form.errors[name]} required={required} className={className}>
      {control}
    </Field>
  );
}

export function useFormContext<T extends FormValues = FormValues>() {
  const form = useContext(FormContext);
  if (!form) throw new Error("useFormContext must be used inside Form");
  return form as Omit<FormContextValue, "values"> & {values: T};
}
