import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";
import { currentWorker } from "@/lib/account";
import {Welcome} from "./Welcome";
import { answers, completeProfile } from "@/lib/professions";
import { profileFor } from "@/lib/worker-profile";
import { put } from "../lib/storage";

export default async function WorkerForm({
  editing = false,
}: {
  editing?: boolean;
}) {
  const worker = await currentWorker();
  if (!worker) redirect("/login");
  if (worker.teamAccess) redirect("/admin");
  const home = process.env.NEXT_PUBLIC_BACKEND_URL && !worker.guest ? "/app/live" : "/app";
  const workerId = worker.id;
  const profile = await profileFor(worker.id);
  if (completeProfile(profile) && !editing) redirect(home);
  async function save(form: FormData) {
    "use server";
    const account = await currentWorker();
    if (!account) redirect("/login");
    if (account.id !== workerId) redirect("/login");
    const entries = answers(form);
    const displayName = editing
      ? String(form.get("displayName") || "").trim()
      : profile?.displayName||account.name;
    if (!displayName || displayName.length > 80)
      throw new Error("Enter a name of up to 80 characters.");
    await put(
      "profiles/" + account.id + ".json",
      JSON.stringify({ ...entries, displayName }),
      { access: "private", allowOverwrite: true, addRandomSuffix: false },
    );
    revalidatePath("/app", "layout");
    redirect(home);
  }
  return <Welcome profile={profile} name={worker.name} editing={editing} save={save}/>;
}
