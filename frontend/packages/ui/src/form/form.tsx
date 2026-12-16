import {
  cloneElement,
  createContext,
  isValidElement,
  useContext,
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
  addListItem: (name: string, value: unknown) => void;
  removeListItem: (name: string, index: number) => void;
};
const FormContext = createContext<FormContextValue | null>(null);

export type FormProps<T extends FormValues = FormValues> = {
  initialValues?: Partial<T>;
  values?: Partial<T>;
  validate?: (values: T) => FormErrors | Promise<FormErrors>;
  onSubmit?: (values: T) => void | Promise<void>;
  onValuesChange?: (changed: Record<string, unknown>, values: T) => void;
  schema?: SchemaAdapter<T>;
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
  onValuesChange,
  schema,
}: FormProps<T>) {
  const [localValues, setLocalValues] = useState<FormValues>(initialValues ?? {});
  const [errors, setErrors] = useState<FormErrors>({});
  const values = (controlled ?? localValues) as T;
  const updateValue = (name: string, value: unknown) => {
    const next = setPath(values, name, value) as T;
    if (controlled === undefined) setLocalValues(next);
    onValuesChange?.({[name]: value}, next);
  };
  const context: FormContextValue = {
    values,
    errors,
    setValue: updateValue,
    addListItem: (name, value) => updateValue(name, [...((getPath(values, name) as unknown[]) ?? []), value]),
    removeListItem: (name, index) =>
      updateValue(
        name,
        ((getPath(values, name) as unknown[]) ?? []).filter((_, itemIndex) => itemIndex !== index),
      ),
  };
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const nextErrors = {...((await schema?.validate(values)) ?? {}), ...((await validate?.(values)) ?? {})};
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
  name?: string;
  label?: ReactNode;
  extra?: ReactNode;
  required?: boolean;
  children: ReactNode;
  className?: string;
  dependencies?: string[];
  shouldUpdate?: (values: FormValues) => boolean;
  error?: ReactNode;
  htmlFor?: string;
};
export function FormItem({
  name,
  label,
  extra,
  required,
  children,
  className,
  dependencies,
  shouldUpdate,
  error,
  htmlFor,
}: FormItemProps) {
  const form = useContext(FormContext);
  if (!form)
    return (
      <Field
        label={label}
        extra={extra}
        error={error}
        required={required}
        htmlFor={htmlFor}
        className={className}
      >
        {children}
      </Field>
    );
  if (!name)
    return (
      <Field
        label={label}
        extra={extra}
        error={error}
        required={required}
        htmlFor={htmlFor}
        className={className}
      >
        {children}
      </Field>
    );
  const control = isValidElement(children)
    ? cloneElement(children as ReactElement<Record<string, unknown>>, {
        value: getPath(form.values, name) ?? (children.props as Record<string, unknown>).value ?? "",
        onChange: (event: unknown) => {
          (children.props as {onChange?: (event: unknown) => void}).onChange?.(event);
          const target = (event as {target?: {type?: string; value?: unknown; checked?: boolean}})?.target;
          form.setValue(name, target?.type === "checkbox" ? target.checked : (target?.value ?? event));
        },
      })
    : children;
  if (shouldUpdate && !shouldUpdate(form.values)) return null;
  void dependencies;
  return (
    <Field label={label} extra={extra} error={form.errors[name]} required={required} className={className}>
      {control}
    </Field>
  );
}

export function FormList({
  name,
  children,
  initialItem = {},
}: {
  name: string;
  initialItem?: unknown;
  children: (
    fields: {key: string; name: string; index: number}[],
    actions: {add: (value?: unknown) => void; remove: (index: number) => void},
  ) => ReactNode;
}) {
  const form = useContext(FormContext);
  if (!form) throw new Error("FormList must be used inside Form");
  const items = (getPath(form.values, name) as unknown[]) ?? [];
  const fields = items.map((_, index) => ({key: `${name}-${index}`, name: `${name}.${index}`, index}));
  return children(fields, {
    add: (value = initialItem) => form.addListItem(name, value),
    remove: (index) => form.removeListItem(name, index),
  });
}

export type SchemaAdapter<T> = {validate: (values: T) => FormErrors | Promise<FormErrors>};
export function zodAdapter<T>(schema: {
  safeParse: (values: T) => {success: boolean; error?: {issues?: {path: PropertyKey[]; message: string}[]}};
}): SchemaAdapter<T> {
  return {
    validate: (values) => {
      const result = schema.safeParse(values);
      if (result.success) return {};
      return Object.fromEntries(
        (result.error?.issues ?? []).map((issue) => [issue.path.join("."), issue.message]),
      );
    },
  };
}
export function jsonSchemaAdapter<T extends FormValues>(schema: {
  required?: string[];
  properties?: Record<string, {type?: string; minLength?: number; maxLength?: number}>;
}): SchemaAdapter<T> {
  return {
    validate: (values) => {
      const errors: FormErrors = {};
      for (const key of schema.required ?? [])
        if (getPath(values, key) == null || getPath(values, key) === "") errors[key] = "Required";
      for (const [key, rule] of Object.entries(schema.properties ?? {})) {
        const value = getPath(values, key);
        if (rule.type && value != null && typeof value !== rule.type) errors[key] = `Expected ${rule.type}`;
        if (typeof value === "string" && rule.minLength != null && value.length < rule.minLength)
          errors[key] = `Minimum length is ${rule.minLength}`;
        if (typeof value === "string" && rule.maxLength != null && value.length > rule.maxLength)
          errors[key] = `Maximum length is ${rule.maxLength}`;
      }
      return errors;
    },
  };
}

export function getPath(value: unknown, path: string): unknown {
  return path
    .split(".")
    .reduce<unknown>(
      (current, part) =>
        current != null && typeof current === "object"
          ? (current as Record<string, unknown>)[part]
          : undefined,
      value,
    );
}
export function setPath<T>(value: T, path: string, nextValue: unknown): T {
  const root = (Array.isArray(value) ? [...value] : {...(value as Record<string, unknown>)}) as Record<
    string,
    unknown
  >;
  const parts = path.split(".");
  let cursor = root;
  parts.forEach((part, index) => {
    if (index === parts.length - 1) cursor[part] = nextValue;
    else {
      const previous = cursor[part];
      cursor[part] = Array.isArray(previous)
        ? [...previous]
        : {...((previous as Record<string, unknown>) ?? {})};
      cursor = cursor[part] as Record<string, unknown>;
    }
  });
  return root as T;
}

export function useFormContext<T extends FormValues = FormValues>() {
  const form = useContext(FormContext);
  if (!form) throw new Error("useFormContext must be used inside Form");
  return form as Omit<FormContextValue, "values"> & {values: T};
}
