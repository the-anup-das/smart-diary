import { jwtVerify } from "jose";

const secretKey = process.env.JWT_SECRET || "super-secret-diary-key-you-should-change";
const key = new TextEncoder().encode(secretKey);

export async function decrypt(input: string): Promise<any> {
  const { payload } = await jwtVerify(input, key, {
    algorithms: ["HS256"],
  });
  return payload;
}
