"""On-demand finite audio controls. The window never starts a recording itself."""
from __future__ import annotations
import json,queue,threading
from .live_audio import audio_devices,capture_turn
from .live_playback import speak_reply
def main():
 import tkinter as tk
 from tkinter import ttk
 root=tk.Tk();root.title("Ultron Voice — conversa por turnos");root.geometry("800x540")
 state=tk.StringVar(value="Selecione os dispositivos. A captura começa apenas ao clicar e encerra em 5 segundos.")
 mic=tk.StringVar();out=tk.StringVar();voice=tk.StringVar(value="Microsoft Maria Desktop");box=queue.Queue();worker=None;cancel=None;closing=False
 f=ttk.Frame(root,padding=16);f.pack(fill="both",expand=True)
 ttk.Label(f,text="Ultron Voice | Captura local por turnos",font=("Segoe UI",16,"bold")).pack(anchor="w")
 ttk.Label(f,text="Microfone fechado fora do teste. Sem escuta contínua. Controle de eco por turnos; AEC não homologado.").pack(anchor="w",pady=8)
 ttk.Label(f,text="Entrada").pack(anchor="w");ci=ttk.Combobox(f,textvariable=mic,state="readonly");ci.pack(fill="x")
 ttk.Label(f,text="Saída").pack(anchor="w");co=ttk.Combobox(f,textvariable=out,state="readonly");co.pack(fill="x")
 ttk.Label(f,text="Voz rápida SAPI instalada (nome exato)").pack(anchor="w");ttk.Entry(f,textvariable=voice).pack(fill="x")
 text=tk.Text(f,height=10,wrap="word");text.pack(fill="both",expand=True,pady=8)
 row=ttk.Frame(f);row.pack(fill="x");ttk.Label(f,textvariable=state,wraplength=750).pack(anchor="w",pady=8)
 def refresh():
  try:
   d=audio_devices();ci["values"]=d["input_devices"];co["values"]=[x["name"] for x in d["output_devices"]]
   state.set("Escolha entrada e saída. Nenhum dispositivo foi selecionado automaticamente.")
  except Exception as e:state.set(str(e))
 def start(kind):
  nonlocal worker,cancel
  if worker and worker.is_alive():return
  if kind=="capture" and not mic.get():state.set("Selecione a entrada.");return
  if kind=="speak" and not out.get():state.set("Selecione a saída.");return
  message=text.get("1.0","end").strip();selected_input=mic.get();selected_output=out.get();selected_voice=voice.get()
  cancel=threading.Event();state.set("Capturando 5 segundos..." if kind=="capture" else "Preparando resposta local...")
  def work():
   try:
    value=capture_turn(selected_input,seconds=5,consent=True,cancel=cancel) if kind=="capture" else speak_reply(message,selected_voice,selected_output,consent=True,cancel=cancel)
    box.put(("done",kind,value))
   except Exception as e:box.put(("error",kind,str(e)))
  worker=threading.Thread(target=work,daemon=False);worker.start()
 def stop():
  if cancel:cancel.set()
  state.set("Encerrando o dispositivo...")
 def poll():
  try:
   while True:
    status,kind,value=box.get_nowait()
    if status=="error":state.set(value)
    elif kind=="capture":
     text.delete("1.0","end");text.insert("1.0",value["transcript"])
     state.set(value["state"]+" | pico "+str(value["peak_dbfs"])+" dBFS | microfone fechado")
    else:state.set("Resposta reproduzida. Saída fechada.")
  except queue.Empty:pass
  if closing and (not worker or not worker.is_alive()):root.destroy();return
  root.after(100,poll)
 def close():
  nonlocal closing
  closing=True;stop()
 ttk.Button(row,text="Atualizar dispositivos",command=refresh).pack(side="left")
 ttk.Button(row,text="Capturar 5 segundos",command=lambda:start("capture")).pack(side="left",padx=8)
 ttk.Button(row,text="Falar texto",command=lambda:start("speak")).pack(side="left")
 ttk.Button(row,text="Cancelar",command=stop).pack(side="left",padx=8)
 root.protocol("WM_DELETE_WINDOW",close);root.after(100,poll);root.mainloop()
if __name__=="__main__":main()
