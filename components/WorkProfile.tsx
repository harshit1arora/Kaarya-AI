"use client";
import { createContext } from "react";
import type { Profile } from "@/lib/professions";

export const WorkProfile = createContext<Profile | null>(null);
