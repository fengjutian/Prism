import {isSlashCommandText,isSlashNamePrefix} from "./slashText";

const commands = [
  {name:"/help", description:"查看可用命令"},
  {name:"/new", description:"为当前 Agent 新建会话"},
] as const;

export function matchSlashCommand(input:string) {
  const text=input.trim();
  if(!isSlashCommandText(text)) return undefined;
  return commands.find(command=>command.name===text.toLowerCase());
}

export function suggestSlashCommands(input:string) {
  if(!isSlashNamePrefix(input)) return [];
  return commands.filter(command=>command.name.startsWith(input.toLowerCase()));
}
