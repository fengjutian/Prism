import {create} from "zustand";

interface DesktopUiState {
  commandOpen: boolean;
  openCommand: () => void;
  closeCommand: () => void;
  setCommandOpen: (open: boolean) => void;
}

export const useDesktopUi = create<DesktopUiState>((set) => ({
  commandOpen: false,
  openCommand: () => set({commandOpen: true}),
  closeCommand: () => set({commandOpen: false}),
  setCommandOpen: (commandOpen) => set({commandOpen}),
}));
