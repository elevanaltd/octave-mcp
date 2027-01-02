===UNSEALED_DOC===
META:
  TYPE::TEST
  VERSION::"1.0.0"
  DESCRIPTION::"A test document without SEAL section"
CONTENT::"This is MODIFIED content that breaks the seal"
§SEAL::SEAL
  SCOPE::"LINES[1,8]"
  ALGORITHM::SHA256
  HASH::"4119778ca3ae8f6af469cc74cf49dd43a77bd81a7d2738830b6c611f09fcaefc"
===END===
