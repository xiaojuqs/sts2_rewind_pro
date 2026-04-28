import tkinter as tk
from tkinter import ttk, messagebox
import json
import os
import shutil
import time
import re
import threading
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

# ==========================================
# ====== 【全局路径配置】 ======
# ==========================================
STEAM_BASE_DIR = r"C:\Users\star\AppData\Roaming\SlayTheSpire2\steam"
BACKUP_ROOT = r"C:\Users\star\Desktop\mod\爽局\联机\11\多人游戏"
# ==========================================

ROOM_STR_TO_ID = {
    "monster": 1, "unknown": 2, "elite": 3, "rest_site": 4,
    "shop": 5, "boss": 6, "treasure": 7, "ancient": 8
}

ROOM_ID_TO_STR = {
    1: "怪物 👹", 2: "问号 ❓", 3: "精英 👿", 4: "休息 ⛺",
    5: "商店 💰", 6: "Boss 💀", 7: "宝箱 🎁", 8: "先古 🌟"
}

def parse_room_type(raw_str):
    s = str(raw_str).lower()
    if "elite" in s: return 3
    if "boss" in s: return 6
    if "shop" in s or "merchant" in s or "store" in s: return 5
    if "rest" in s or "camp" in s: return 4
    if "treasure" in s or "chest" in s: return 7
    if "monster" in s or "enemy" in s: return 1
    if "ancient" in s or "start" in s: return 8
    return 2 

# ==========================================
# 核心功能一：后台监控处理引擎
# ==========================================
class SpireRewindHandler(FileSystemEventHandler):
    def __init__(self, update_callback=None):
        self.update_callback = update_callback
        self.is_paused = False 

    def on_any_event(self, event):
        if self.is_paused or event.is_directory: return
        filepath = getattr(event, 'dest_path', event.src_path)
        if "Rewind_Backups" in filepath or BACKUP_ROOT in filepath: return
        filename = os.path.basename(filepath)
        if filename.endswith('.mpsave') or filename.endswith('.spsave'):
            if ".backup" not in filename and ".corrupt" not in filename:
                self.process_save_file(filepath, filename)

    def process_save_file(self, file_path, filename):
        save_state = self.parse_mpsave_with_retry(file_path)
        if not save_state: return
            
        steam_id = "DefaultAccount"
        path_parts = file_path.replace('/', '\\').split('\\')
        if "steam" in path_parts:
            idx = path_parts.index("steam")
            if idx + 1 < len(path_parts): steam_id = path_parts[idx + 1]

        base_name = filename.split('.')[0]
        safe_name = re.sub(r'[\\/*?:"<>|]', "_", base_name)
        
        # 【分支核心逻辑】：检查是否有路由重定向
        target_folder = safe_name
        mapping_file = os.path.join(BACKUP_ROOT, steam_id, "active_mapping.json")
        if os.path.exists(mapping_file):
            try:
                with open(mapping_file, 'r', encoding='utf-8') as f:
                    mapping = json.load(f)
                    if safe_name in mapping:
                        target_folder = mapping[safe_name]
            except: pass

        run_dir = os.path.join(BACKUP_ROOT, steam_id, target_folder)
        checkpoint_dir = os.path.join(run_dir, "checkpoints")
        index_file = os.path.join(checkpoint_dir, "index.json")

        if not os.path.exists(checkpoint_dir):
            os.makedirs(checkpoint_dir)
            print(f"[+] 检测到新对局/分支，创建时光机目录: [{steam_id}] -> {target_folder}")

        index_data = self.load_index(index_file, save_state["RunStartTime"], original_name=safe_name)
        index_data["RunStatus"] = save_state["RunStatus"]
        
        entries = index_data["Entries"]
        current_seq = index_data["NextSequence"]
        
        act_idx = save_state["ActIndex"]
        floor = save_state["FloorNumber"]
        is_combat_in_progress = save_state["IsCombatInProgress"]

        save_time = int(time.time())
        is_new_room = True
        
        if len(entries) > 0:
            last_entry = entries[-1]
            if last_entry["ActIndex"] == act_idx and last_entry["FloorNumber"] == floor:
                is_new_room = False

        data_updated = False

        if is_new_room:
            seq_str = f"{current_seq:04d}"
            checkpoint_filename = f"checkpoint_{seq_str}.save"
            dest_path = os.path.join(checkpoint_dir, checkpoint_filename)
            
            try:
                shutil.copy2(file_path, dest_path)
                new_entry = {
                    "Sequence": current_seq, "RunStartTime": index_data["RunStartTime"], "SaveTime": save_time,
                    "ActIndex": save_state["ActIndex"], "MapCoord": save_state["MapCoord"], "FloorNumber": floor,
                    "MapPointType": save_state["MapPointType"], "CurrentHp": save_state["CurrentHp"],
                    "MaxHp": save_state["MaxHp"], "Gold": save_state["Gold"], "IsActStart": save_state["IsActStart"],
                    "FileName": checkpoint_filename, "ResolvedFileName": "", "HasResolvedCheckpoint": False
                }
                index_data["Entries"].append(new_entry)
                index_data["NextSequence"] += 1
                data_updated = True
            except Exception: pass

        else:
            last_entry = entries[-1]
            if is_combat_in_progress:
                data_updated = True 
            elif last_entry["HasResolvedCheckpoint"] and last_entry.get("ResolvedGold", last_entry["Gold"]) == save_state["Gold"] and last_entry.get("ResolvedHp", last_entry["CurrentHp"]) == save_state["CurrentHp"]:
                data_updated = True 
            else:
                seq_str = f"{last_entry['Sequence']:04d}"
                resolved_filename = f"checkpoint_{seq_str}_resolved.save"
                dest_path = os.path.join(checkpoint_dir, resolved_filename)
                
                try:
                    shutil.copy2(file_path, dest_path)
                    last_entry["SaveTime"] = save_time
                    last_entry["ResolvedHp"] = save_state["CurrentHp"] 
                    last_entry["ResolvedGold"] = save_state["Gold"]
                    last_entry["ResolvedFileName"] = resolved_filename
                    last_entry["HasResolvedCheckpoint"] = True
                    data_updated = True
                except Exception: pass

        if data_updated:
            with open(index_file, 'w', encoding='utf-8') as f:
                json.dump(index_data, f, indent=2, ensure_ascii=False)
            if self.update_callback:
                self.update_callback(target_folder, steam_id)

    def parse_mpsave_with_retry(self, filepath, retries=3):
        for _ in range(retries):
            try:
                with open(filepath, 'r', encoding='utf-8') as f: data = json.load(f)
                
                act_index = data.get("current_act_index", 0)
                history = data.get("map_point_history", [])
                floor = sum(len(act) for act in history) + 1
                
                raw_room_type = "unknown"
                if len(history) > act_index and len(history[act_index]) > 0:
                    raw_room_type = history[act_index][-1].get("map_point_type", "unknown")
                
                mapped_room_type = parse_room_type(raw_room_type)
                
                visited_coords = data.get("visited_map_coords", [])
                map_coord = visited_coords[-1] if len(visited_coords) > 0 else {"col": 0, "row": 0}
                is_act_start = (len(history) > act_index and len(history[act_index]) == 1)
                
                pre_finished = data.get("pre_finished_room")
                is_combat_in_progress = (pre_finished and pre_finished.get("is_pre_finished") is True)
                
                players = data.get("players", [])
                current_hp = max_hp = gold = total_hp = 0
                if len(players) > 0:
                    p1 = players[0]
                    current_hp = p1.get("current_hp", 0); max_hp = p1.get("max_hp", 0); gold = p1.get("gold", 0)
                    total_hp = sum(p.get("current_hp", 0) for p in players)

                run_start_time = data.get("start_time", int(time.time()))
                win_time = data.get("win_time", 0)

                run_status = "⛺ 节点间安全"
                if win_time > 0: run_status = "🏆 已通关"
                elif total_hp <= 0: run_status = "💀 已团灭"
                elif is_combat_in_progress: run_status = "⚔️ 战斗中途"

                return {
                    "ActIndex": act_index, "FloorNumber": floor, "RawRoomType": raw_room_type,
                    "MapPointType": mapped_room_type, "MapCoord": map_coord, "IsActStart": is_act_start,
                    "IsCombatInProgress": is_combat_in_progress, "CurrentHp": current_hp, "MaxHp": max_hp,
                    "Gold": gold, "RunStartTime": run_start_time, "RunStatus": run_status
                }
            except Exception: time.sleep(0.3)
        return None

    def load_index(self, index_file, start_time, original_name=""):
        if os.path.exists(index_file):
            try:
                with open(index_file, 'r', encoding='utf-8') as f: return json.load(f)
            except: pass
        return {
            "SchemaVersion": 1, "RunStartTime": start_time, "OriginalSaveName": original_name, 
            "NextSequence": 1, "RunStatus": "▶ 进行中", "Entries": []
        }


# ==========================================
# 核心功能二：前端 UI 界面
# ==========================================
class RewindApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Slay the Spire 2 - 完美时光机 (多线分支版)")
        self.root.geometry("700x580")
        self.root.configure(bg="#2b2b2b")
        
        self.entries_data = []
        self.run_mapping = {}
        
        self.current_index_path = ""
        self.current_backup_dir = ""
        self.current_save_dir = ""
        self.current_target_save = ""
        self.current_folder_name = ""

        os.makedirs(STEAM_BASE_DIR, exist_ok=True)
        os.makedirs(BACKUP_ROOT, exist_ok=True)

        self.setup_ui()
        self.scan_steam_ids()
        self.scan_runs()

        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

    def restart_watchdog(self):
        if not self.current_save_dir or not os.path.exists(self.current_save_dir): return
        if hasattr(self, 'observer'):
            self.observer.stop()
            self.observer.join()

        self.observer = Observer()
        self.handler = SpireRewindHandler(update_callback=lambda r_name, s_id: self.root.after(0, self.auto_refresh, r_name, s_id))
        self.observer.schedule(self.handler, self.current_save_dir, recursive=True)
        self.observer.start()
        
        steam_id = self.current_save_dir.split(os.sep)[-4] if len(self.current_save_dir.split(os.sep)) >= 4 else "未知"
        self.status_label.config(text=f"✓ 监控启动 | 当前账号: {steam_id}", fg="#5cb85c")

    def auto_refresh(self, updated_run_name, updated_steam_id):
        current_steam_id = self.steam_combo.get()
        if current_steam_id == updated_steam_id:
            current_selection = self.run_combo.get()
            current_run_folder = self.run_mapping.get(current_selection, "")
            self.scan_runs() 
            if current_run_folder == updated_run_name or not current_selection or "没有" in current_selection:
                for display_name, folder_name in self.run_mapping.items():
                    if folder_name == updated_run_name:
                        self.run_combo.set(display_name)
                        self.on_run_selected(None)
                        break

    def setup_ui(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", background="#333333", foreground="white", fieldbackground="#333333", rowheight=25)
        style.configure("Treeview.Heading", background="#444444", foreground="white")
        style.map('Treeview', background=[('selected', '#5a9bd5')])

        top_frame = tk.Frame(self.root, bg="#2b2b2b", pady=10)
        top_frame.pack(fill=tk.X, padx=10)

        account_frame = tk.Frame(top_frame, bg="#2b2b2b")
        account_frame.pack(fill=tk.X, pady=(0, 5))
        tk.Label(account_frame, text="Steam 账号:", fg="white", bg="#2b2b2b", font=("微软雅黑", 10), width=10, anchor="w").pack(side=tk.LEFT)
        self.steam_combo = ttk.Combobox(account_frame, state="readonly", width=50, font=("微软雅黑", 9))
        self.steam_combo.pack(side=tk.LEFT, padx=10)
        self.steam_combo.bind("<<ComboboxSelected>>", self.on_steam_selected)
        tk.Button(account_frame, text="🔄 刷新全部", command=self.refresh_all, bg="#555555", fg="white", relief=tk.FLAT).pack(side=tk.RIGHT)

        run_frame = tk.Frame(top_frame, bg="#2b2b2b")
        run_frame.pack(fill=tk.X)
        tk.Label(run_frame, text="选择对局:", fg="white", bg="#2b2b2b", font=("微软雅黑", 10), width=10, anchor="w").pack(side=tk.LEFT)
        self.run_combo = ttk.Combobox(run_frame, state="readonly", width=50, font=("微软雅黑", 9))
        self.run_combo.pack(side=tk.LEFT, padx=10)
        self.run_combo.bind("<<ComboboxSelected>>", self.on_run_selected)

        columns = ("Floor", "Status", "Room", "HP", "Gold")
        self.tree = ttk.Treeview(self.root, columns=columns, show="headings", selectmode="browse")
        self.tree.heading("Floor", text="楼层")
        self.tree.heading("Status", text="状态")
        self.tree.heading("Room", text="房间类型")
        self.tree.heading("HP", text="血量")
        self.tree.heading("Gold", text="金币")

        self.tree.column("Floor", width=60, anchor="center")
        self.tree.column("Status", width=80, anchor="center")
        self.tree.column("Room", width=120, anchor="center")
        self.tree.column("HP", width=100, anchor="center")
        self.tree.column("Gold", width=80, anchor="center")

        self.tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        bottom_frame = tk.Frame(self.root, bg="#2b2b2b", pady=10)
        bottom_frame.pack(fill=tk.X)

        self.status_label = tk.Label(bottom_frame, text="等待初始化...", fg="#aaaaaa", bg="#2b2b2b", font=("微软雅黑", 9))
        self.status_label.pack(side=tk.LEFT, padx=10)

        # 【核心修改】：左右两个回档按钮
        btn_frame = tk.Frame(bottom_frame, bg="#2b2b2b")
        btn_frame.pack(side=tk.RIGHT, padx=10)
        
        tk.Button(btn_frame, text="✂️ 原地回档 (抹除未来)", command=lambda: self.do_rewind(branch=False), bg="#d9534f", fg="white", font=("微软雅黑", 9, "bold"), relief=tk.FLAT, padx=8, pady=3).pack(side=tk.RIGHT, padx=5)
        tk.Button(btn_frame, text="🌿 创建分支 (保留未来)", command=lambda: self.do_rewind(branch=True), bg="#5cb85c", fg="white", font=("微软雅黑", 9, "bold"), relief=tk.FLAT, padx=8, pady=3).pack(side=tk.RIGHT, padx=5)

    def refresh_all(self):
        self.scan_steam_ids()
        self.scan_runs()

    def scan_steam_ids(self):
        try:
            if not os.path.exists(STEAM_BASE_DIR):
                self.steam_combo.set("未找到 Steam 目录")
                return
            steam_ids = [d for d in os.listdir(STEAM_BASE_DIR) if os.path.isdir(os.path.join(STEAM_BASE_DIR, d)) and d.isdigit()]
            self.steam_combo['values'] = steam_ids
            
            if steam_ids and not self.steam_combo.get():
                self.steam_combo.current(0)
                self.on_steam_selected(None)
            elif not steam_ids:
                self.steam_combo.set("没有找到任何账号存档")
        except Exception: pass

    def on_steam_selected(self, event):
        selected_id = self.steam_combo.get()
        if not selected_id or not selected_id.isdigit(): return

        self.current_save_dir = os.path.join(STEAM_BASE_DIR, selected_id, r"profile1\saves\MoreSaves")
        os.makedirs(self.current_save_dir, exist_ok=True)
        
        self.restart_watchdog()
        self.scan_runs() 

    def scan_runs(self):
        self.run_mapping.clear()
        self.run_combo['values'] = []
        self.tree.delete(*self.tree.get_children())
        
        selected_id = self.steam_combo.get()
        if not selected_id or not selected_id.isdigit(): return

        target_backup_dir = os.path.join(BACKUP_ROOT, selected_id)
        if not os.path.exists(target_backup_dir):
            self.run_combo.set("该账号暂无备份")
            return

        try:
            runs = [d for d in os.listdir(target_backup_dir) if os.path.isdir(os.path.join(target_backup_dir, d))]
            # 排序：带分支的放在一起，按名字排
            runs.sort(reverse=True)
            display_values = []
            
            for r in runs:
                index_path = os.path.join(target_backup_dir, r, "checkpoints", "index.json")
                status = "▶ 进行中"
                if os.path.exists(index_path):
                    try:
                        with open(index_path, 'r', encoding='utf-8') as f:
                            idx_data = json.load(f)
                            status = idx_data.get("RunStatus", "▶ 进行中")
                    except: pass
                
                # 标识一下分支
                branch_tag = "🌿" if "_分支" in r else "📄"
                display_name = f"{branch_tag} [{status}] {r}"
                
                self.run_mapping[display_name] = r
                display_values.append(display_name)

            self.run_combo['values'] = display_values
            if display_values:
                self.run_combo.current(0)
                self.on_run_selected(None)
            else:
                self.run_combo.set("该账号暂无备份")
        except Exception: pass

    def on_run_selected(self, event):
        display_name = self.run_combo.get()
        selected_run = self.run_mapping.get(display_name)
        selected_id = self.steam_combo.get()
        
        if not selected_run or not self.current_save_dir or not selected_id: return

        self.current_folder_name = selected_run
        run_folder = os.path.join(BACKUP_ROOT, selected_id, selected_run)
        self.current_backup_dir = os.path.join(run_folder, "checkpoints")
        self.current_index_path = os.path.join(self.current_backup_dir, "index.json")
        
        # 提取真正的存档名（去掉 _分支X）
        real_save_name = selected_run.split('_分支')[0]
        
        mp_target = os.path.join(self.current_save_dir, f"{real_save_name}.mpsave")
        sp_target = os.path.join(self.current_save_dir, f"{real_save_name}.spsave")
        
        if os.path.exists(sp_target) and not os.path.exists(mp_target): self.current_target_save = sp_target
        else: self.current_target_save = mp_target

        self.load_data()

    def set_active_routing(self, real_save_name, target_folder_name):
        """告诉后台监控，把 real_save_name 的存盘文件，路由到 target_folder_name 里"""
        selected_id = self.steam_combo.get()
        if not selected_id: return
        mapping_file = os.path.join(BACKUP_ROOT, selected_id, "active_mapping.json")
        
        mapping = {}
        if os.path.exists(mapping_file):
            try:
                with open(mapping_file, 'r', encoding='utf-8') as f: mapping = json.load(f)
            except: pass
            
        mapping[real_save_name] = target_folder_name
        
        with open(mapping_file, 'w', encoding='utf-8') as f:
            json.dump(mapping, f, ensure_ascii=False)

    def load_data(self):
        for item in self.tree.get_children(): self.tree.delete(item)
        self.entries_data.clear()

        if not os.path.exists(self.current_index_path): return

        try:
            with open(self.current_index_path, 'r', encoding='utf-8') as f: data = json.load(f)
            entries = data.get("Entries", [])
            for idx, entry in enumerate(entries):
                floor = f"F{entry.get('FloorNumber', 0)}"
                room_type = ROOM_ID_TO_STR.get(entry.get("MapPointType", 0), "未知")
                
                hp_pre = f"{entry.get('CurrentHp', 0)}/{entry.get('MaxHp', 0)}"
                gold_pre = str(entry.get("Gold", 0))
                self.tree.insert("", tk.END, iid=f"{idx}_pre", values=(floor, "▶ 战前", room_type, hp_pre, gold_pre))
                
                if entry.get("HasResolvedCheckpoint", False):
                    r_hp_val = entry.get("ResolvedHp", entry.get('CurrentHp', 0))
                    hp_post = f"{r_hp_val}/{entry.get('MaxHp', 0)}"
                    gold_post = str(entry.get("ResolvedGold", entry.get("Gold", 0)))
                    self.tree.insert("", tk.END, iid=f"{idx}_post", values=(floor, "⏹ 战后", room_type, hp_post, gold_post))

                self.entries_data.append(entry)

            if entries: self.tree.yview_moveto(1)
        except Exception: pass


    # ==========================================
    # 【终极核心】：支持分支的时光倒流
    # ==========================================
    def do_rewind(self, branch=False):
        if not self.current_target_save: return
        selected = self.tree.selection()
        if not selected:
            messagebox.showwarning("提示", "请先在列表中选中一个要回档的节点！")
            return

        selected_iid = selected[0]
        idx_str, state_type = selected_iid.split('_')
        idx = int(idx_str)
        entry = self.entries_data[idx]

        if state_type == "post":
            target_backup_file = entry.get("ResolvedFileName")
            status_str = "战后"
        else:
            target_backup_file = entry.get("FileName")
            status_str = "战前"

        if not target_backup_file: return
        
        source_path = os.path.join(self.current_backup_dir, target_backup_file)
        if not os.path.exists(source_path):
            messagebox.showerror("错误", f"找不到备份文件：\n{source_path}")
            return

        floor_str = f"F{entry.get('FloorNumber', 0)}"
        
        if branch:
            msg = f"确定要从 【{floor_str} {status_str}】 创建新分支吗？\n\n这会保留当前时间线，并开辟一条新时间线覆盖游戏存档。"
        else:
            msg = f"确定要原地回到 【{floor_str} {status_str}】 吗？\n\n注意：这将会【永久抹除】此节点之后的所有历史记录！"

        confirm = messagebox.askyesno("时光机确认", msg)
        
        if confirm:
            try:
                self.handler.is_paused = True
                
                with open(self.current_index_path, 'r', encoding='utf-8') as f:
                    index_data = json.load(f)
                
                real_save_name = index_data.get("OriginalSaveName", self.current_folder_name.split('_分支')[0])
                
                if branch:
                    # ====== 🌿 逻辑 A：创建分支 ======
                    selected_id = self.steam_combo.get()
                    base_dir = os.path.join(BACKUP_ROOT, selected_id)
                    
                    # 寻找可用的分支编号
                    branch_num = 1
                    while os.path.exists(os.path.join(base_dir, f"{real_save_name}_分支{branch_num}")):
                        branch_num += 1
                    
                    new_branch_name = f"{real_save_name}_分支{branch_num}"
                    new_branch_dir = os.path.join(base_dir, new_branch_name)
                    new_checkpoint_dir = os.path.join(new_branch_dir, "checkpoints")
                    os.makedirs(new_checkpoint_dir)
                    
                    # 拷贝需要的文件 (只拷 <= 当前 sequence 的文件)
                    for i in range(idx + 1):
                        e = index_data["Entries"][i]
                        sf = e.get("FileName")
                        rf = e.get("ResolvedFileName")
                        if sf and os.path.exists(os.path.join(self.current_backup_dir, sf)):
                            shutil.copy2(os.path.join(self.current_backup_dir, sf), os.path.join(new_checkpoint_dir, sf))
                        if rf and os.path.exists(os.path.join(self.current_backup_dir, rf)):
                            # 如果选的是战前，且是最后一条记录，就不拷它的战后文件
                            if state_type == "pre" and i == idx: continue
                            shutil.copy2(os.path.join(self.current_backup_dir, rf), os.path.join(new_checkpoint_dir, rf))

                    # 截断数据并写入新分支的 index.json
                    index_data["Entries"] = index_data["Entries"][:idx + 1]
                    if state_type == "pre":
                        index_data["Entries"][-1]["HasResolvedCheckpoint"] = False
                        index_data["Entries"][-1]["ResolvedFileName"] = ""
                        index_data["Entries"][-1].pop("ResolvedHp", None)
                        index_data["Entries"][-1].pop("ResolvedGold", None)
                    index_data["NextSequence"] = index_data["Entries"][-1]["Sequence"] + 1
                    
                    with open(os.path.join(new_checkpoint_dir, "index.json"), 'w', encoding='utf-8') as f:
                        json.dump(index_data, f, indent=2, ensure_ascii=False)

                    # 更新路由：告诉后台监控，接下来这个存档的变动请写入新分支
                    self.set_active_routing(real_save_name, new_branch_name)
                    
                    # 覆盖游戏存档
                    shutil.copy2(source_path, self.current_target_save)
                    
                    # 刷新并跳转到新分支
                    self.root.after(1000, lambda: setattr(self.handler, 'is_paused', False))
                    self.auto_refresh(new_branch_name, selected_id)
                    messagebox.showinfo("分支创建成功", f"成功跃迁至新时间线：\n[{new_branch_name}]\n\n旧时间线已安全保留。请在游戏中加载存档。")

                else:
                    # ====== ✂️ 逻辑 B：原地截断 ======
                    index_data["Entries"] = index_data["Entries"][:idx + 1]
                    if state_type == "pre":
                        index_data["Entries"][-1]["HasResolvedCheckpoint"] = False
                        index_data["Entries"][-1]["ResolvedFileName"] = ""
                        index_data["Entries"][-1].pop("ResolvedHp", None)
                        index_data["Entries"][-1].pop("ResolvedGold", None)
                    index_data["NextSequence"] = index_data["Entries"][-1]["Sequence"] + 1
                    
                    with open(self.current_index_path, 'w', encoding='utf-8') as f:
                        json.dump(index_data, f, indent=2, ensure_ascii=False)

                    # 更新路由：确保当前操作的文件夹就是接下来的接收端
                    self.set_active_routing(real_save_name, self.current_folder_name)

                    shutil.copy2(source_path, self.current_target_save)
                    self.root.after(1000, lambda: setattr(self.handler, 'is_paused', False))
                    self.load_data()
                    messagebox.showinfo("截断成功", "未来已被抹除，时间线已收束！\n\n请在游戏内加载存档。")

            except Exception as e:
                self.handler.is_paused = False
                messagebox.showerror("覆盖失败", f"发生了意外错误：\n{e}")

    def on_closing(self):
        if hasattr(self, 'observer'):
            self.observer.stop()
            self.observer.join()
        self.root.destroy()

if __name__ == "__main__":
    root = tk.Tk()
    app = RewindApp(root)
    root.mainloop()