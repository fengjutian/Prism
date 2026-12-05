/**
 * 当前登录人的资料（`/me/profile`）。
 *
 * 为什么要有这层 store，而不是让页面自己 `useState`：
 * 标题栏的头像、资料页的表单要读**同一份**数据，改完头像后标题栏必须立刻变。
 * 另外资料页和标题栏都会触发加载，这里用一个在途 promise 去重，
 * 避免同一屏上两个组件各发一次请求。
 */
import {create} from "zustand";
import {api} from "../api";
import type {Profile} from "../types";

interface ProfileState {
  profile: Profile | null;
  loading: boolean;
  /** 在途请求：并发调用共享同一个，避免重复拉取。 */
  inFlight: Promise<Profile> | null;
  /** 读资料；`force` 为真时忽略缓存（删除头像后要重新读）。 */
  load: (force?: boolean) => Promise<Profile>;
  /** 写入新的资料（保存成功、上传头像后由调用方回填）。 */
  apply: (profile: Profile) => void;
  reset: () => void;
}

export const useProfile = create<ProfileState>((set, get) => ({
  profile: null,
  loading: false,
  inFlight: null,
  load: (force = false) => {
    const current = get();
    if (!force && current.profile) return Promise.resolve(current.profile);
    if (!force && current.inFlight) return current.inFlight;
    const inFlight = api
      .profile()
      .then((profile) => {
        set({profile, loading: false, inFlight: null});
        return profile;
      })
      .catch((error) => {
        set({loading: false, inFlight: null});
        throw error;
      });
    set({loading: true, inFlight});
    return inFlight;
  },
  apply: (profile) => set({profile}),
  reset: () => set({profile: null, loading: false, inFlight: null}),
}));
