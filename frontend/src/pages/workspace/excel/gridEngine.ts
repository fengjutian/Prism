import {UniverSheetsCorePreset} from "@univerjs/preset-sheets-core";
import "@univerjs/preset-sheets-core/lib/index.css";
import Core0 from "@univerjs/preset-sheets-core/locales/zh-CN";
import Core1 from "@univerjs/preset-sheets-core/locales/en-US";
import {UniverSheetsFilterPreset} from "@univerjs/preset-sheets-filter";
import "@univerjs/preset-sheets-filter/lib/index.css";
import Filter0 from "@univerjs/preset-sheets-filter/locales/zh-CN";
import Filter1 from "@univerjs/preset-sheets-filter/locales/en-US";
import {UniverSheetsSortPreset} from "@univerjs/preset-sheets-sort";
import "@univerjs/preset-sheets-sort/lib/index.css";
import Sort0 from "@univerjs/preset-sheets-sort/locales/zh-CN";
import Sort1 from "@univerjs/preset-sheets-sort/locales/en-US";
import {UniverSheetsFindReplacePreset} from "@univerjs/preset-sheets-find-replace";
import "@univerjs/preset-sheets-find-replace/lib/index.css";
import FindReplace0 from "@univerjs/preset-sheets-find-replace/locales/zh-CN";
import FindReplace1 from "@univerjs/preset-sheets-find-replace/locales/en-US";
import {UniverSheetsConditionalFormattingPreset} from "@univerjs/preset-sheets-conditional-formatting";
import "@univerjs/preset-sheets-conditional-formatting/lib/index.css";
import ConditionalFormatting0 from "@univerjs/preset-sheets-conditional-formatting/locales/zh-CN";
import ConditionalFormatting1 from "@univerjs/preset-sheets-conditional-formatting/locales/en-US";
import {UniverSheetsDataValidationPreset} from "@univerjs/preset-sheets-data-validation";
import "@univerjs/preset-sheets-data-validation/lib/index.css";
import DataValidation0 from "@univerjs/preset-sheets-data-validation/locales/zh-CN";
import DataValidation1 from "@univerjs/preset-sheets-data-validation/locales/en-US";
import {createUniver, LocaleType, mergeLocales, type IWorkbookData} from "@univerjs/presets";
export function startGrid(container: HTMLElement, english: boolean, data: Partial<IWorkbookData>) {
  const {univer, univerAPI} = createUniver({
    locale: english ? LocaleType.EN_US : LocaleType.ZH_CN,
    locales: {
      [LocaleType.ZH_CN]: mergeLocales(
        Core0,
        Filter0,
        Sort0,
        FindReplace0,
        ConditionalFormatting0,
        DataValidation0,
      ),
      [LocaleType.EN_US]: mergeLocales(
        Core1,
        Filter1,
        Sort1,
        FindReplace1,
        ConditionalFormatting1,
        DataValidation1,
      ),
    },
    presets: [
      UniverSheetsCorePreset({container}),
      UniverSheetsFilterPreset(),
      UniverSheetsSortPreset(),
      UniverSheetsFindReplacePreset(),
      UniverSheetsConditionalFormattingPreset(),
      UniverSheetsDataValidationPreset(),
    ],
  });
  try {
    const book = univerAPI.createWorkbook(data);
    return {
      book,
      dispose: () => univer.dispose(),
      watch: (cb: () => void) =>
        univerAPI.addEvent(univerAPI.Event.CommandExecuted, (command) => {
          if (command.type === 2) cb();
        }),
    };
  } catch (error) {
    univer.dispose();
    throw error;
  }
}
export type Engine = ReturnType<typeof startGrid>;
