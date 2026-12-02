import {Avatar, Style} from "@dicebear/core";
import voxelBot from "@dicebear/styles/voxel-bot.json" with {type:"json"};
import initials from "@dicebear/styles/initials.json" with {type:"json"};
const s1=new Style(voxelBot), s2=new Style(initials);
console.log(new Avatar(s1,{seed:"a",size:32}).toDataUri().length, new Avatar(s2,{seed:"b",size:32}).toDataUri().length);
